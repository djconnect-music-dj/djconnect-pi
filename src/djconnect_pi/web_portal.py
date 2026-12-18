from __future__ import annotations

import base64
import json
import re
from html import escape
from importlib.resources import files

from .brand_theme import colors, css_color
from .i18n import LANGUAGES, SUPPORTED_LANGUAGES, TRANSLATIONS

PORTAL_I18N_KEYS = (
    "loading",
    "connected",
    "not_paired",
    "nothing_playing",
    "volume",
    "session_volume_reduce",
    "repeat_off",
    "repeat_one",
    "repeat_context",
    "output_device",
    "session_output_switch_unconfirmed",
    "none",
    "refresh",
    "refreshing",
    "queue",
    "playlists",
    "queue_update_failed",
    "playlists_update_failed",
    "settings",
    "language",
    "system_language",
    "log_level",
    "off",
    "brightness",
    "screen_off",
    "check_updates",
    "reset_pairing",
    "reboot_device",
    "shutdown_device",
    "about",
    "copy_logs",
    "refresh_logs",
    "logs_missing",
    "command_sent",
    "command_failed",
    "refreshed",
    "status_failed",
    "logs_refreshed",
    "logs_failed",
    "copied",
    "copy_failed",
    "settings_saved",
    "save_failed",
    "language_saved",
    "log_level_saved",
    "log_level_off",
    "log_level_debug",
    "log_level_info",
    "log_level_warning",
    "log_level_error",
    "brightness_saved",
    "screen_timeout_saved",
    "empty_queue",
    "empty_playlists",
    "no_diagnostics",
    "reset_pairing_confirm",
    "reboot_confirm",
    "shutdown_confirm",
    "games",
    "score",
    "high",
    "game_pong",
    "game_asteroids",
    "game_fly",
    "game_pacman",
    "tap_to_play",
    "up",
    "down",
    "left",
    "right",
    "fire",
    "reset",
    "game_help_pong",
    "game_help_asteroids",
    "game_help_fly",
    "game_help_pacman",
)


def index_html(version: str) -> bytes:
    theme = colors()
    theme_css = ";".join(f"--brand-{key}:{css_color(value)}" for key, value in theme.items())
    version_text = escape(version)
    portal_i18n = {
        language: {key: TRANSLATIONS[language][key] for key in PORTAL_I18N_KEYS}
        for language in SUPPORTED_LANGUAGES
    }
    portal_i18n_json = json.dumps(portal_i18n, ensure_ascii=False, sort_keys=True)
    language_options = "".join(
        f'<option value="{escape(language)}">{escape(LANGUAGES[language])}</option>'
        for language in SUPPORTED_LANGUAGES
    )
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="{theme['background']}">
  <meta name="application-name" content="DJConnect">
  <title>DJConnect</title>
  <link rel="icon" type="image/png" sizes="32x32" href="brand-mark-32.png">
  <style>
    :root {{
      color-scheme: dark;
      {theme_css};
      --bg:var(--brand-background); --panel:var(--brand-surface); --panel2:var(--brand-surfaceRaised);
      --line:var(--brand-border); --text:var(--brand-text); --muted:var(--brand-muted);
      --purple:var(--brand-purple); --blue:var(--brand-blue); --green:var(--brand-success); --red:var(--brand-danger);
      --brand-gradient-start:var(--brand-buttonStart); --brand-gradient-mid:var(--brand-buttonMid); --brand-gradient-end:var(--brand-buttonEnd);
      --brand-accent:var(--brand-cyan); --brand-accent-soft:var(--brand-surfaceRaised);
      --brand-shadow:rgba(99,138,255,.20);
    }}
    * {{ box-sizing:border-box; }}
    .brand-lockup {{ display:block; width:min(100%,600px); height:auto; }}
    body {{
      margin:0; min-height:100vh; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
      color:var(--text); background:radial-gradient(circle at 20% 10%,var(--brand-backgroundStart) 0,var(--brand-backgroundMid) 48%,var(--bg) 100%);
    }}
    header {{ position:sticky; top:0; z-index:2; padding:18px; background:var(--brand-glass); backdrop-filter:blur(18px); border-bottom:1px solid var(--line); }}
    h1 {{ margin:0; font-size:28px; letter-spacing:0; }}
    .sub {{ margin-top:4px; color:var(--muted); font-weight:700; }}
    main {{ width:min(1120px,100%); margin:0 auto; padding:16px; display:grid; gap:14px; grid-template-columns:1fr; }}
    section {{ background:linear-gradient(135deg,var(--panel),var(--panel2)); border:1px solid var(--line); border-radius:8px; padding:16px; box-shadow:0 14px 50px rgba(0,0,0,.18); }}
    h2 {{ margin:0 0 12px; font-size:18px; color:var(--text); }}
    .grid {{ display:grid; gap:10px; }}
    .wide {{ grid-column:1 / -1; }}
    .now {{ display:grid; grid-template-columns:132px 1fr; gap:16px; align-items:center; }}
    .art {{ width:132px; height:132px; border-radius:8px; object-fit:cover; background:var(--brand-surface); border:1px solid var(--line); }}
    .title {{ font-size:34px; font-weight:850; line-height:1.04; overflow-wrap:anywhere; }}
    .artist {{ color:var(--muted); font-size:20px; margin-top:4px; }}
    .status {{ display:flex; align-items:center; gap:8px; color:var(--muted); font-weight:700; min-width:0; overflow-wrap:anywhere; }}
    .dot {{ width:14px; height:14px; border-radius:50%; background:var(--red); box-shadow:0 0 14px currentColor; flex:0 0 auto; }}
    .dot.ok {{ background:var(--green); }}
    .controls {{ display:grid; grid-template-columns:repeat(5,92px); gap:16px; margin-top:14px; align-items:center; }}
    .control-button {{ min-height:92px; width:92px; border-radius:14px; font-size:38px; box-shadow:inset 0 -3px 0 rgba(0,0,0,.18),0 8px 18px var(--brand-shadow); }}
    .control-button.active {{ border-color:var(--brand-focus); background:linear-gradient(135deg,var(--brand-gradient-start),var(--brand-gradient-end)); }}
    .volume-head {{ display:flex; align-items:center; justify-content:space-between; color:var(--brand-accent); font-size:26px; font-weight:850; margin:18px 0 6px; }}
    .volume-controls {{ display:grid; grid-template-columns:56px 1fr 56px; gap:10px; align-items:center; }}
    #volumeReduce {{ grid-column:1 / -1; }}
    button, select, input {{
      min-height:48px; border-radius:8px; border:1px solid var(--line);
      background:linear-gradient(135deg,var(--brand-gradient-start),var(--brand-gradient-end));
      color:var(--text); font-size:17px; font-weight:800; padding:8px 12px;
    }}
    select, input {{ background:var(--brand-surface); font-weight:700; width:100%; }}
    input[type="range"] {{ accent-color:var(--brand-accent); }}
    button.secondary {{ background:var(--brand-surfaceRaised); }}
    button.warning {{ background:var(--brand-warningSurface); color:var(--brand-warning); }}
    button.danger {{ background:var(--brand-dangerSurface); color:var(--brand-danger); }}
    .row {{ display:grid; grid-template-columns:148px 1fr; gap:10px; padding:8px 0; border-top:1px solid rgba(255,255,255,.08); }}
    .row:first-child {{ border-top:0; }}
    .key {{ color:var(--muted); font-weight:800; }}
    .value {{ overflow-wrap:anywhere; }}
    .list {{ display:grid; gap:10px; max-height:480px; overflow:auto; }}
    .item {{ display:grid; grid-template-columns:64px minmax(0,1fr) 58px; gap:12px; align-items:center; min-height:76px; padding:8px; border:1px solid var(--line); border-radius:8px; background:var(--brand-background); text-align:left; }}
    .item:disabled {{ opacity:.45; }}
    .thumb {{ width:64px; height:64px; border-radius:8px; object-fit:cover; background:linear-gradient(135deg,var(--brand-gradient-start),var(--brand-gradient-end)); display:flex; align-items:center; justify-content:center; color:var(--text); font-size:24px; }}
    .item-title {{ display:block; font-size:18px; font-weight:850; overflow-wrap:anywhere; }}
    .item-sub {{ display:block; color:var(--muted); font-size:14px; font-weight:400; margin-top:2px; overflow-wrap:anywhere; }}
    .play {{ display:grid; place-items:center; border-radius:50%; height:54px; width:54px; font-size:22px; background:linear-gradient(135deg,var(--brand-gradient-start),var(--brand-gradient-end)); }}
    .game-wrap {{ display:grid; gap:10px; }}
    .game-tabs {{ display:grid; grid-template-columns:repeat(4,1fr); gap:8px; }}
    .game-tabs button.active {{ border-color:var(--brand-focus); background:linear-gradient(135deg,var(--brand-gradient-start),var(--brand-gradient-end)); }}
    .game-board {{ position:relative; }}
    #gameCanvas {{ display:block; width:100%; aspect-ratio:320/170; border:1px solid var(--line); border-radius:8px; background:#05080a; touch-action:none; image-rendering:pixelated; }}
    #gameStart {{ position:absolute; left:50%; top:50%; transform:translate(-50%,-50%); }}
    .game-hud {{ display:flex; justify-content:space-between; gap:10px; color:var(--muted); font-weight:800; }}
    .game-controls {{ display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:8px; }}
    .game-controls button {{ min-height:54px; padding:6px; }}
    .diag-list {{ display:grid; gap:8px; }}
    .diag {{ display:grid; grid-template-columns:1fr auto; gap:10px; align-items:center; padding:10px; border:1px solid var(--line); border-radius:8px; background:var(--brand-background); }}
    .diag-name {{ font-weight:850; }}
    .diag-detail {{ color:var(--muted); font-size:13px; margin-top:2px; overflow-wrap:anywhere; }}
    .chip {{ border-radius:999px; padding:5px 9px; font-weight:900; font-size:12px; text-transform:uppercase; letter-spacing:.02em; background:var(--brand-accent-soft); color:var(--text); border:1px solid var(--brand-accent); }}
    .chip.running {{ background:rgba(52,214,95,.22); color:#97ffb1; border:1px solid rgba(52,214,95,.44); }}
    .chip.stopped {{ background:rgba(255,193,7,.18); color:#ffe08a; border:1px solid rgba(255,193,7,.42); }}
    .chip.failed {{ background:rgba(255,91,91,.20); color:#ffb5b5; border:1px solid rgba(255,91,91,.48); }}
    .chip.unknown {{ background:rgba(160,170,195,.18); color:#d8defa; border:1px solid rgba(160,170,195,.36); }}
    .two {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
    pre {{ margin:0; min-height:260px; max-height:420px; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; background:rgba(4,3,18,.68); border:1px solid var(--line); border-radius:8px; padding:12px; font:14px/1.35 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }}
    .toast {{ position:fixed; left:50%; bottom:28px; width:max-content; max-width:calc(100% - 32px); opacity:0; transform:translate(-50%,16px); transition:.18s; background:linear-gradient(90deg,var(--brand-gradient-start),var(--brand-gradient-mid) 52%,var(--brand-gradient-end)); border:2px solid rgba(255,255,255,.70); border-radius:999px; padding:16px 28px; font-weight:900; font-size:18px; color:var(--text); z-index:20; }}
    .toast::before {{ content:"▶"; display:inline-block; margin-right:14px; font-size:18px; }}
    .toast.show {{ opacity:1; transform:translate(-50%,0); }}
    button.busy {{ opacity:.72; cursor:progress; }}
    @media (min-width:840px) {{ main {{ grid-template-columns:1.1fr .9fr; }} }}
    @media (max-width:640px) {{ .now {{ grid-template-columns:1fr; }} .controls {{ grid-template-columns:repeat(2,1fr); }} .two {{ grid-template-columns:1fr; }} .row {{ grid-template-columns:1fr; }} }}
    button:focus-visible, select:focus-visible, input:focus-visible {{ outline:3px solid var(--brand-focus); outline-offset:3px; }}
    button:disabled, select:disabled, input:disabled {{ color:var(--brand-disabledText); background:var(--brand-disabledStart); cursor:default; }}
    option {{ color:var(--text); background:var(--brand-surface); }}
  </style>
</head>
<body>
  <header>
    <h1><picture><source media="(min-width:548px)" srcset="brand-wordmark-primary-dark.png">
      <img class="brand-lockup" src="brand-wordmark-compact-dark.png" alt="DJConnect"></picture></h1>
    <div class="sub">Raspberry Pi web portal · v{version_text} · <a style="color:white" href="https://djconnect.dev">djconnect.dev</a></div>
  </header>
  <main>
    <section class="wide">
      <div class="status"><span id="statusDot" class="dot"></span><span id="statusText">Laden...</span></div>
      <div class="now" style="margin-top:14px">
        <img id="art" class="art" alt="">
        <div><div id="title" class="title">-</div><div id="artist" class="artist">-</div></div>
      </div>
      <div class="controls">
        <button class="control-button" onclick="cmd('previous')">⏮</button>
        <button class="control-button" onclick="cmd(playCommand())" id="playButton">▶</button>
        <button class="control-button" onclick="cmd('next')">⏭</button>
        <button class="control-button" onclick="toggleShuffle()" id="shuffleButton">⇄</button>
        <button class="control-button" onclick="toggleRepeat()" id="repeatButton">↻</button>
      </div>
      <div class="grid" style="margin-top:14px">
        <div class="volume-head"><span data-i18n="volume">Volume</span><span id="volumePercent">—</span></div>
        <div class="volume-controls">
          <button id="volumeDecrease" onclick="adjustVolume(-10)" disabled>-10</button>
          <input id="volume" type="range" min="0" max="60" value="0" disabled>
          <button id="volumeIncrease" onclick="adjustVolume(10)" disabled>+10</button>
          <button id="volumeReduce" onclick="reduceVolume()" data-i18n="session_volume_reduce" hidden disabled></button>
        </div>
        <label><span data-i18n="output_device">Uitvoerapparaat</span> <select id="outputs" onchange="selectOutput(this.value)"></select></label>
        <button id="refreshButton" onclick="refreshAll(true)" data-i18n="refresh">Verversen</button>
      </div>
    </section>
    <section>
      <h2 data-i18n="queue">Wachtrij</h2>
      <div id="queue" class="list"></div>
    </section>
    <section>
      <h2 data-i18n="playlists">Afspeellijsten</h2>
      <div id="playlists" class="list"></div>
    </section>
    <section class="wide">
      <h2 data-i18n="games">Games</h2>
      <div class="game-wrap">
        <div id="gameTabs" class="game-tabs"></div>
        <div class="game-hud"><span id="gameName">Paddle Rally</span><span><span data-i18n="score">Score</span> <span id="gameScore">0</span> · <span data-i18n="high">Beste</span> <span id="gameHigh">0</span></span></div>
        <div class="game-board">
          <canvas id="gameCanvas" width="320" height="170" tabindex="0"></canvas>
          <button type="button" id="gameStart" onclick="startGame()" data-i18n="tap_to_play">Tap to play</button>
        </div>
        <div id="gameControls" class="game-controls"></div>
        <div id="gameHelp" class="sub"></div>
      </div>
    </section>
    <section>
      <h2 data-i18n="settings">Instellingen</h2>
      <div class="grid">
        <label><span data-i18n="language">Language</span> <select id="language" onchange="saveSettings(t('language_saved'), this.value)"><option value="system" data-i18n="system_language">System language</option>{language_options}</select></label>
        <label><span data-i18n="log_level">Logniveau</span> <select id="logLevel" onchange="saveLogLevel(this.value)">
          <option value="OFF" data-i18n="log_level_off">Uit</option>
          <option value="DEBUG" data-i18n="log_level_debug">Debug</option>
          <option value="INFO" data-i18n="log_level_info">Info</option>
          <option value="WARNING" data-i18n="log_level_warning">Waarschuwing</option>
          <option value="ERROR" data-i18n="log_level_error">Fout</option>
        </select></label>
        <label><span data-i18n="brightness">Schermhelderheid</span> <input id="brightness" type="range" min="10" max="100" oninput="saveSettingsDebounced(t('brightness_saved'))" onchange="saveSettings(t('brightness_saved'))"></label>
        <label><span data-i18n="screen_off">Scherm uit na seconden</span> <select id="timeout" onchange="saveSettings(t('screen_timeout_saved'))"><option>30</option><option>60</option><option>90</option><option>120</option><option>180</option><option>240</option><option>300</option><option>600</option></select></label>
        <label><span data-i18n="websocket_fast_path">WebSocket fast path</span> <input id="websocketFastPath" type="checkbox" onchange="saveSettings()"></label>
        <button onclick="cmd('check_updates')" data-i18n="check_updates">Controleer op updates</button>
        <button class="danger" onclick="confirm(t('reset_pairing_confirm'))&&cmd('forget_pairing')" data-i18n="reset_pairing">Opnieuw koppelen</button>
        <button class="warning" onclick="confirm(t('reboot_confirm'))&&cmd('reboot')" data-i18n="reboot_device">Apparaat herstarten</button>
        <button class="danger" onclick="confirm(t('shutdown_confirm'))&&cmd('shutdown')" data-i18n="shutdown_device">Apparaat uitschakelen</button>
      </div>
    </section>
    <section>
      <h2 data-i18n="about">Over</h2>
      <div id="about" class="grid"></div>
    </section>
    <section>
      <h2>Diagnostics</h2>
      <div id="diagnostics" class="diag-list"></div>
    </section>
    <section class="wide" id="logSection" hidden>
      <h2>Logs</h2>
      <div class="two" style="margin-bottom:10px"><button class="secondary" onclick="copyLogs()" data-i18n="copy_logs">Logs kopiëren</button><button id="logsRefreshButton" class="secondary" onclick="refreshLogs(true)" data-i18n="refresh_logs">Logs verversen</button></div>
      <pre id="logs">Logs laden...</pre>
    </section>
  </main>
  <div id="toast" class="toast"></div>
<script>
let state = {{}};
let settingsTimer = 0;
let toastTimer = 0;
let nextStateRead = 0;
let appliedStateRead = 0;
const mediaReads = new Map();
let translatedLanguage = '';
const I18N = {portal_i18n_json};
function currentLanguage() {{ return state.settings?.language || 'en'; }}
function t(key) {{ const lang = currentLanguage(); return (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key; }}
function translateStatic() {{
  const language = currentLanguage();
  if (language === translatedLanguage) return;
  translatedLanguage = language;
  document.documentElement.lang = language;
  for (const el of document.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  renderGameShell();
}}
function toast(message) {{
  const el = document.getElementById('toast');
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 5000);
}}
async function api(path, options={{}}) {{
  const res = await fetch(path, Object.assign({{headers:{{'Content-Type':'application/json'}}}}, options));
  const data = await res.json();
  if (!res.ok || data.success === false) throw new Error(data.message || data.error || `HTTP ${{res.status}}`);
  return data;
}}
function postCommand(command, payload) {{
  return api('/api/portal/command', {{method:'POST', body:JSON.stringify({{command, ...payload}})}});
}}
async function readPortalState(include) {{
  const read = ++nextStateRead;
  const data = await api('/api/portal/state?include=' + include);
  if (read < appliedStateRead) return;
  appliedStateRead = read;
  const connected = data.paired && data.backend_available;
  const sameOutput = volumeOutputKey(data.playback) === volumeOutputKey(state.playback);
  if (!connected) mediaReads.clear();
  else if (!sameOutput) mediaReads.delete('queue');
  render({{...data, queue:connected && sameOutput ? state.queue : [], playlists:connected ? state.playlists : [],
    logs:include === 'logs' ? data.logs : state.logs}});
}}
function refreshMedia(kind) {{
  if (mediaReads.has(kind)) return mediaReads.get(kind);
  const request = api('/api/portal/media?kind=' + kind).then(data => {{
    if (mediaReads.get(kind) !== request || !state.paired || !state.backend_available) return;
    state[kind] = data.items;
    if (kind === 'queue') renderMediaList(kind, state[kind], 'play_context_at', 'empty_queue');
    else renderMediaList(kind, state[kind], 'start_playlist', 'empty_playlists');
  }}).finally(() => {{
    if (mediaReads.get(kind) === request) mediaReads.delete(kind);
  }});
  mediaReads.set(kind, request);
  return request;
}}
function playCommand() {{ return state.playback && state.playback.is_playing ? 'pause' : 'play'; }}
function toggleShuffle() {{
  cmd('set_shuffle', {{value: !state.playback?.shuffle}}, document.getElementById('shuffleButton'));
}}
function toggleRepeat() {{
  const current = (state.playback && state.playback.repeat_state) || 'off';
  const value = current === 'off' ? 'track' : current === 'track' ? 'context' : 'off';
  cmd('set_repeat', {{value}}, document.getElementById('repeatButton'));
}}
async function cmd(command, payload={{}}, pendingControl=null) {{
  if (pendingControl?.disabled) return;
  if (pendingControl) pendingControl.disabled = true;
  try {{
    await postCommand(command, payload);
    if (command === 'play_context_at' || command === 'start_playlist') mediaReads.delete('queue');
    toast(t('command_sent'));
    if (pendingControl) {{
      await new Promise(resolve => setTimeout(resolve, 450));
      await readPortalState('').catch(err => toast(`${{t('status_failed')}}: ${{err.message}}`));
    }} else setTimeout(refreshAll, 450);
  }} catch (err) {{
    toast(`${{t('command_failed')}}: ${{err.message}}`);
  }} finally {{
    if (pendingControl) pendingControl.disabled = false;
  }}
}}
async function selectOutput(value) {{
  if (outputSelector.disabled) return;
  outputSelector.disabled = true;
  syncVolume();
  try {{
    await postCommand('set_output', {{value}});
    for (const delay of [450, 350, 700]) {{
      await new Promise(resolve => setTimeout(resolve, delay));
      await readPortalState('settings');
      if (state.backend_available !== false && outputSelector.dataset.confirmedOutput === value) {{
        refreshMedia('queue').catch(() => toast(t('queue_update_failed')));
        toast(t('command_sent'));
        return;
      }}
    }}
    toast(t('session_output_switch_unconfirmed'));
  }} catch (err) {{
    toast(`${{t('command_failed')}}: ${{err.message}}`);
  }} finally {{
    outputSelector.disabled = false;
    renderOutputs(state.playback || {{}});
    syncVolume();
  }}
}}
function setBusy(id, busy, label) {{
  const el = document.getElementById(id);
  if (!el) return;
  if (busy) {{
    el.dataset.label = el.textContent;
    el.textContent = label || t('refreshing');
    el.classList.add('busy');
    el.disabled = true;
  }} else {{
    el.textContent = el.dataset.label || t('refresh');
    el.classList.remove('busy');
    el.disabled = false;
  }}
}}
function renderLogs(text, reset=false) {{
  const logs = document.getElementById('logs');
  if (logs.textContent === text) {{
    if (reset) logs.scrollTop = logs.scrollHeight;
    return;
  }}
  const selection = window.getSelection();
  if (!reset && selection && !selection.isCollapsed && selection.containsNode(logs, true)) return;
  const followTail = reset || logs.scrollHeight - logs.clientHeight - logs.scrollTop <= 2;
  logs.textContent = text;
  if (followTail) logs.scrollTop = logs.scrollHeight;
}}
function settingsPayload() {{
  return {{
    log_level: document.getElementById('logLevel').value,
    screen_brightness_percent: Number(document.getElementById('brightness').value),
    screen_timeout_seconds: Number(document.getElementById('timeout').value),
    websocket_fast_path_enabled: document.getElementById('websocketFastPath').checked
  }};
}}
async function saveSettings(message=t('settings_saved'), languageChoice=null) {{
  try {{
    const payload = languageChoice === 'system' ? {{language_follows_system:true}}
      : languageChoice ? {{language:languageChoice, language_follows_system:false}} : settingsPayload();
    if (!state.settings) state.settings = {{}};
    Object.assign(state.settings, payload);
    translateStatic();
    await api('/api/portal/command', {{method:'POST', body:JSON.stringify({{command:'settings', ...payload}})}});
    toast(message);
    setTimeout(refreshAll, 350);
  }} catch (err) {{ toast(`${{t('save_failed')}}: ${{err.message}}`); }}
}}
function saveSettingsDebounced(message) {{
  clearTimeout(settingsTimer);
  settingsTimer = setTimeout(() => saveSettings(message), 220);
}}
function saveLogLevel(level) {{
  const label = t('log_level_' + level.toLowerCase());
  return saveSettings(t('log_level_saved').replace('{{level}}', () => label));
}}
function escapeHtml(value) {{
  return String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}}
function itemHtml(item, command) {{
  const art = item.imageUrl ? `<img class="thumb" src="${{escapeHtml(item.imageUrl)}}" alt="">` : `<span class="thumb" aria-hidden="true">♪</span>`;
  const title = escapeHtml(item.title || '-');
  const sub = escapeHtml(item.subtitle || '');
  const payload = item.uri ? mediaPayload(command, item) : null;
  const usable = payload !== null;
  const encoded = usable ? encodeURIComponent(JSON.stringify(payload)).replaceAll("'", '%27') : '';
  const action = usable ? `onclick="playMedia('${{command}}','${{encoded}}')"` : 'disabled';
  const play = usable ? '<span class="play" aria-hidden="true">▶</span>' : '';
  return `<button type="button" class="item" ${{action}}>${{art}}<span><span class="item-title">${{title}}</span><span class="item-sub">${{sub}}</span></span>${{play}}</button>`;
}}
const mediaMarkup = {{}};
function renderMediaList(id, items, command, emptyKey) {{
  const markup = items.length ? items.map(item => itemHtml(item, command)).join('')
    : `<div class="sub">${{escapeHtml(t(emptyKey))}}</div>`;
  /* Keep the same button focused across an unchanged status refresh. */
  if (mediaMarkup[id] === markup) return;
  document.getElementById(id).innerHTML = markup;
  mediaMarkup[id] = markup;
}}
function mediaPayload(command, item) {{
  const uri = item.uri || item.value || '';
  if (!uri) return null;
  if (command === 'start_playlist') return {{value:uri, uri:uri, context_uri:uri}};
  const value = {{uri:uri}};
  if (item.title) value.title = item.title;
  if (item.artist || item.subtitle) value.artist = item.artist || item.subtitle;
  const index = Number.isInteger(item.index) && item.index >= 0 ? item.index : item.sourceIndex;
  if (Number.isInteger(index) && index >= 0) value.index = index;
  const context = item.context_uri || item.contextUri || item.queue_context || item.queueContext || '';
  if (context) {{
    value.context_uri = context;
    if (context.startsWith('spotify:playlist:') || context.startsWith('spotify:album:') || context.startsWith('spotify:show:')) value.offset_uri = uri;
  }}
  return {{value:value, play:true}};
}}
function playMedia(command, encodedPayload) {{
  cmd(command, JSON.parse(decodeURIComponent(encodedPayload)));
}}
const gameDefs = [
  {{id:'pong', key:'game_pong'}}, {{id:'asteroids', key:'game_asteroids'}}, {{id:'fly', key:'game_fly'}}, {{id:'pacman', key:'game_pacman'}}
];
const gameHighScoreKey = 'djconnect-pi-game-high';
function loadGameHighScores() {{
  try {{
    const saved = JSON.parse(localStorage.getItem(gameHighScoreKey) || '{{}}');
    const high = {{}};
    for (const {{id}} of gameDefs) {{
      const score = saved?.[id];
      if (Number.isSafeInteger(score) && score >= 0) high[id] = score;
    }}
    return high;
  }} catch (_) {{
    return {{}};
  }}
}}
let game = {{id:'pong', score:0, high:loadGameHighScores(), playing:false, t:0, pause:0, flash:0, ex:[]}};
function sfx(kind) {{
  try {{
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = sfx.ctx || (sfx.ctx = new AudioCtx());
    const o = ctx.createOscillator(), g = ctx.createGain();
    const freq = {{start:220, move:180, fire:760, pellet:520, power:300, ghost:880, death:90, hit:430, wall:260, explode:120, crash:70, gameover:100}}[kind] || 240;
    o.type = 'square'; o.frequency.setValueAtTime(freq, ctx.currentTime);
    o.frequency.exponentialRampToValueAtTime(Math.max(40, freq * .55), ctx.currentTime + .09);
    g.gain.setValueAtTime(.025, ctx.currentTime); g.gain.exponentialRampToValueAtTime(.001, ctx.currentTime + .10);
    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + .11);
    if (navigator.vibrate) navigator.vibrate(8);
  }} catch (_) {{}}
}}
function gameSetScore(v) {{
  game.score = v;
  if ((game.high[game.id] || 0) < v) {{
    game.high[game.id] = v;
    try {{
      localStorage.setItem(gameHighScoreKey, JSON.stringify(game.high));
    }} catch (_) {{
      /* Keep the current round available when browser storage is disabled. */
    }}
  }}
}}
function gameReset(playing = game.playing) {{
  Object.assign(game, {{score:0, playing, t:0, pause:0, flash:0, ex:[], stars:Array.from({{length:34}},()=>({{x:Math.random()*320,y:25+Math.random()*135,s:.4+Math.random()*2,p:Math.random()*6}})),
    paddleY:85, ballX:160, ballY:85, ballVX:3, ballVY:2, shipX:160, bullet:false, bulletY:120, planeY:85, shot:false, shotX:58,
    pacX:46, pacY:86, pacDX:1, pacDY:0, ghostX:250, ghostY:86, vuln:0, death:0, pellets:Array.from({{length:32}},(_,i)=>i), power:[0,7,24,31] }});
  resetMeteor(); resetObstacle(); renderGameShell();
  gameStartButton.hidden = playing;
  updateGameTimer();
  if (playing) sfx('start');
}}
function resetMeteor() {{ game.metX=40+Math.random()*240; game.metY=30; game.metSize=6+Math.random()*7; game.metSpeed=.9+Math.random()*1.3+Math.min(game.score/35,1.4); game.metShape=Math.floor(Math.random()*3); }}
function resetObstacle() {{ game.obsX=310; game.obsY=48+Math.random()*92; game.obsShape=Math.floor(Math.random()*4); game.obsColor=['#9a6b3f','#e879f9','#38bdf8','#facc15'][game.obsShape]; }}
function selectGame(id) {{ game.id=id; gameReset(false); }}
function startGame() {{
  if (game.playing) return;
  game.playing = true;
  if (document.activeElement === gameStartButton) gameSurface.focus({{preventScroll:true}});
  gameStartButton.hidden = true;
  updateGameTimer();
  sfx('start');
}}
function gameMove(dx,dy) {{
  startGame();
  sfx('move');
  if (game.id==='pong') game.paddleY=Math.max(42,Math.min(126,game.paddleY+dy*13));
  else if (game.id==='asteroids') game.shipX=Math.max(24,Math.min(296,game.shipX+dx*15));
  else if (game.id==='fly') game.planeY=Math.max(52,Math.min(138,game.planeY+dy*13));
  else {{ if (dx) {{game.pacDX=dx; game.pacDY=0;}} if (dy) {{game.pacDY=dy; game.pacDX=0;}} }}
}}
function gameFire() {{ startGame(); if (game.id==='asteroids'&&!game.bullet){{game.bullet=true;game.bulletY=120;sfx('fire');}} if(game.id==='fly'&&!game.shot){{game.shot=true;game.shotX=58;sfx('fire');}} }}
function gameBoom(x,y,c) {{ game.ex.push({{x,y,c,a:0}}); }}
function gameOver(kind) {{ game.flash=12; gameSetScore(0); sfx(kind||'gameover'); }}
function gameTick() {{
  game.t++;
  for (const st of game.stars||[]) {{ st.x-=st.s*(game.id==='fly'?1.8:.45); st.p+=.08; if(st.x<0){{st.x=320;st.y=25+Math.random()*135;}} }}
  for (let i=game.ex.length-1;i>=0;i--) if (++game.ex[i].a>18) game.ex.splice(i,1);
  if (game.pause>0) {{ game.pause--; drawGame(); return; }}
  if (game.flash>0) game.flash--;
  if (game.id==='pong') {{
    game.ballX+=game.ballVX; game.ballY+=game.ballVY;
    if(game.ballY<=42||game.ballY>=156){{game.ballVY*=-1;sfx('wall');}}
    if(game.ballX>=306){{game.ballVX=-Math.abs(game.ballVX);sfx('wall');}}
    if(game.ballX<=30){{ if(Math.abs(game.ballY-game.paddleY)<22){{game.ballVX=Math.abs(game.ballVX);game.hit=8;gameSetScore(game.score+1);sfx('hit');}} else {{gameOver('gameover');game.ballX=160;game.ballY=86;game.pause=28;}} }}
  }} else if (game.id==='asteroids') {{
    game.metY+=game.metSpeed;
    if(game.bullet){{game.bulletY-=8;if(game.bulletY<34)game.bullet=false;else if(Math.abs(game.metX-game.shipX)<game.metSize+8&&Math.abs(game.metY-game.bulletY)<game.metSize+8){{game.bullet=false;gameBoom(game.metX,game.metY,'#ff6fb3');gameSetScore(game.score+1);sfx('explode');resetMeteor();}}}}
    if(game.metY>152){{gameOver('gameover');resetMeteor();}}
  }} else if (game.id==='fly') {{
    game.obsX-=4+Math.min(Math.floor(game.score/6),4);
    if(game.shot){{game.shotX+=9;if(game.shotX>310)game.shot=false;else if(Math.abs(game.shotX-game.obsX)<16&&Math.abs(game.planeY-game.obsY)<24){{game.shot=false;gameBoom(game.obsX,game.obsY,'#facc15');gameSetScore(game.score+1);sfx('explode');resetObstacle();}}}}
    if(game.obsX<20){{gameSetScore(game.score+1);resetObstacle();}}
    if(game.obsX<66&&game.obsX>28&&Math.abs(game.planeY-game.obsY)<28){{gameBoom(48,game.planeY,'#ff5b5b');gameOver('crash');resetObstacle();}}
  }} else {{
    if(game.death>0){{ if(--game.death===0){{gameSetScore(0);gameReset();}} drawGame(); return; }}
    game.pacX=Math.max(28,Math.min(292,game.pacX+game.pacDX*4)); game.pacY=Math.max(44,Math.min(150,game.pacY+game.pacDY*4)); if(game.vuln>0)game.vuln--;
    const step=game.vuln>0?1:1.35+Math.min(Math.floor(game.score/14)*.45,1.8); if(Math.abs(game.ghostX-game.pacX)>2)game.ghostX+=game.ghostX<game.pacX?step:-step; if(Math.abs(game.ghostY-game.pacY)>2)game.ghostY+=game.ghostY<game.pacY?step:-step;
    for(let p=0;p<game.pellets.length;p++){{ const pellet=game.pellets[p], px=48+(pellet%8)*28, py=52+Math.floor(pellet/8)*28; if(Math.abs(px-game.pacX)<10&&Math.abs(py-game.pacY)<10){{game.pellets.splice(p,1); if(game.power.includes(pellet)){{game.vuln=210;gameSetScore(game.score+3);sfx('power');}}else{{gameSetScore(game.score+1);sfx('pellet');}} break;}} }}
    if(!game.pellets.length)gameReset();
    if(Math.abs(game.ghostX-game.pacX)<14&&Math.abs(game.ghostY-game.pacY)<14){{ if(game.vuln>0){{gameSetScore(game.score+5);game.ghostX=250;game.ghostY=86;game.vuln=0;sfx('ghost');}} else {{game.flash=12;game.death=34;sfx('death');}} }}
  }}
  drawGame();
}}
function drawGame() {{
  const c=document.getElementById('gameCanvas'); if(!c) return; const x=c.getContext('2d'); x.clearRect(0,0,320,170); x.fillStyle='#05080a'; x.fillRect(0,0,320,170);
  if(game.id==='asteroids'||game.id==='fly') for(const st of game.stars||[]){{x.fillStyle=`rgba(255,255,255,${{game.id==='fly'?.28:.32+Math.sin(st.p)*.18}})`; game.id==='fly'?x.fillRect(st.x,st.y,8+st.s*4,1):x.fillRect(st.x,st.y,1.2,1.2);}}
  x.strokeStyle='#26383d'; x.strokeRect(1,1,318,168); x.fillStyle='#c9b8ff'; x.font='14px sans-serif'; x.fillText(t(gameDefs.find(g=>g.id===game.id).key),12,20);
  if(game.id==='pong'){{x.setLineDash([5,7]);x.strokeStyle='rgba(255,255,255,.22)';x.beginPath();x.moveTo(160,28);x.lineTo(160,150);x.stroke();x.setLineDash([]);x.fillStyle='#ff9f43';x.fillRect(18-(game.hit?2:0),game.paddleY-17,game.hit?12:8,34);if(game.hit)game.hit--;x.fillStyle='#1db954';x.beginPath();x.arc(game.ballX,game.ballY,4,0,7);x.fill();}}
  else if(game.id==='asteroids'){{x.strokeStyle='#4aa3ff';x.beginPath();x.moveTo(game.shipX,128);x.lineTo(game.shipX-9,146);x.lineTo(game.shipX+9,146);x.closePath();x.stroke();x.strokeStyle=['#ff6fb3','#facc15','#a78bfa'][game.metShape];x.beginPath();game.metShape===0?x.arc(game.metX,game.metY,game.metSize,0,7):game.metShape===1?x.rect(game.metX-game.metSize,game.metY-game.metSize,game.metSize*2,game.metSize*2):(x.moveTo(game.metX,game.metY-game.metSize),x.lineTo(game.metX+game.metSize,game.metY+game.metSize),x.lineTo(game.metX-game.metSize,game.metY+game.metSize*.8),x.closePath());x.stroke();if(game.bullet){{x.fillStyle='#48d8ff';x.fillRect(game.shipX-2,game.bulletY,4,10);}}}}
  else if(game.id==='fly'){{x.fillStyle='#48d8ff';x.beginPath();x.moveTo(62,game.planeY);x.lineTo(30,game.planeY-12);x.lineTo(30,game.planeY+12);x.closePath();x.fill();x.fillStyle=game.obsColor;x.beginPath();game.obsShape===0?x.fillRect(game.obsX-8,game.obsY-18,16,36):game.obsShape===1?(x.arc(game.obsX,game.obsY,13,0,7),x.fill()):game.obsShape===2?(x.moveTo(game.obsX,game.obsY-18),x.lineTo(game.obsX+16,game.obsY),x.lineTo(game.obsX,game.obsY+18),x.lineTo(game.obsX-16,game.obsY),x.closePath(),x.fill()):x.fillRect(game.obsX-14,game.obsY-8,28,16);if(game.shot){{x.fillStyle='#d9fbff';x.fillRect(game.shotX,game.planeY-2,14,4);}}}}
  else {{x.fillStyle='rgba(255,255,255,.82)';for(const p of game.pellets){{x.beginPath();x.arc(48+(p%8)*28,52+Math.floor(p/8)*28,game.power.includes(p)?5:2,0,7);x.fill();}}const dir=game.pacDX<0?Math.PI:game.pacDY<0?4.71:game.pacDY>0?1.57:0;x.fillStyle='#ffe35a';x.beginPath();x.moveTo(game.pacX,game.pacY);x.arc(game.pacX,game.pacY,10,dir+.6,dir+6.28-.6);x.closePath();x.fill();x.fillStyle='#111827';x.beginPath();x.arc(game.pacX+(game.pacDX||.7)*3,game.pacY+(game.pacDY?game.pacDY*3:-4),1.8,0,7);x.fill();if(game.death){{x.strokeStyle='#fff7ad';x.beginPath();x.arc(game.pacX,game.pacY,16+(34-game.death)*.7,0,7);x.stroke();}}const blink=game.vuln>0&&Math.floor(game.vuln/12)%2===0;x.fillStyle=game.vuln>0?(blink?'#e0f2fe':'#3b82f6'):'#ff6fb3';x.beginPath();x.arc(game.ghostX,game.ghostY-2,9,Math.PI,0);x.lineTo(game.ghostX+9,game.ghostY+9);x.lineTo(game.ghostX+4,game.ghostY+5);x.lineTo(game.ghostX,game.ghostY+9);x.lineTo(game.ghostX-4,game.ghostY+5);x.lineTo(game.ghostX-9,game.ghostY+9);x.closePath();x.fill();}}
  for(const b of game.ex){{x.globalAlpha=Math.max(0,1-b.a/18);x.strokeStyle=b.c;x.lineWidth=3;x.beginPath();x.arc(b.x,b.y,4+b.a*1.5,0,7);x.stroke();x.globalAlpha=1;}} if(game.flash){{x.strokeStyle='#ff5b5b';x.lineWidth=5;x.strokeRect(4,4,312,162);}}
  document.getElementById('gameScore').textContent=game.score; document.getElementById('gameHigh').textContent=game.high[game.id]||0;
}}
function renderGameShell() {{
  const tabs=document.getElementById('gameTabs'); if(!tabs) return; tabs.innerHTML=gameDefs.map(g=>`<button class="${{g.id===game.id?'active':''}}" onclick="selectGame('${{g.id}}')">${{t(g.key)}}</button>`).join('');
  document.getElementById('gameName').textContent=t(gameDefs.find(g=>g.id===game.id).key); document.getElementById('gameHelp').textContent=t('game_help_'+(game.id==='pong'?'pong':game.id==='asteroids'?'asteroids':game.id==='fly'?'fly':'pacman'));
  const dirs=game.id==='pacman'?[['↑',0,-1],['↓',0,1],['←',-1,0],['→',1,0]]:game.id==='asteroids'?[['←',-1,0],['→',1,0]]:[['↑',0,-1],['↓',0,1]];
  document.getElementById('gameControls').innerHTML=dirs.map(d=>`<button onclick="gameMove(${{d[1]}},${{d[2]}})">${{d[0]}}</button>`).join('')+(game.id==='asteroids'||game.id==='fly'?`<button onclick="gameFire()">${{t('fire')}}</button>`:'')+`<button onclick="gameReset()">${{t('reset')}}</button>`;
  drawGame();
}}
const gameSurface = document.getElementById('gameCanvas');
const gameStartButton = document.getElementById('gameStart');
let gameTimer = null;
let gameInView = false;
function updateGameTimer() {{
  if (game.playing && gameInView && !document.hidden) {{
    if (gameTimer === null) gameTimer = setInterval(gameTick, 33);
  }} else if (gameTimer !== null) {{
    clearInterval(gameTimer);
    gameTimer = null;
  }}
}}
const gameVisibility = new IntersectionObserver(([entry]) => {{
  gameInView = entry.isIntersecting;
  updateGameTimer();
}});
document.addEventListener('visibilitychange', updateGameTimer);
gameSurface.addEventListener('keydown', event => {{
  if (event.altKey || event.ctrlKey || event.metaKey || event.defaultPrevented) return;
  const key = event.key;
  if ((key === 'ArrowUp' || key === 'ArrowDown') && game.id !== 'asteroids') {{
    gameMove(0, key === 'ArrowUp' ? -1 : 1);
  }} else if ((key === 'ArrowLeft' || key === 'ArrowRight') && (game.id === 'asteroids' || game.id === 'pacman')) {{
    gameMove(key === 'ArrowLeft' ? -1 : 1, 0);
  }} else if (key === ' ' && (game.id === 'asteroids' || game.id === 'fly')) {{
    gameFire();
  }} else {{
    return;
  }}
  event.preventDefault();
}});
gameSurface.addEventListener('pointerdown', event => {{
  gameSurface.focus({{preventScroll: true}});
  startGame();
  const rect = gameSurface.getBoundingClientRect();
  const x = (event.clientX - rect.left) / rect.width * 320;
  const y = (event.clientY - rect.top) / rect.height * 170;
  if (game.id === 'pong') game.paddleY = Math.max(42, Math.min(126, y));
  else if (game.id === 'asteroids') game.shipX = Math.max(24, Math.min(296, x));
  else if (game.id === 'fly') game.planeY = Math.max(52, Math.min(138, y));
  else if (Math.abs(x - game.pacX) > Math.abs(y - game.pacY)) gameMove(x < game.pacX ? -1 : 1, 0);
  else gameMove(0, y < game.pacY ? -1 : 1);
}});
const volumeSlider = document.getElementById('volume');
const outputSelector = document.getElementById('outputs');
const volumeDecrease = document.getElementById('volumeDecrease');
const volumeIncrease = document.getElementById('volumeIncrease');
const volumeReduce = document.getElementById('volumeReduce');
let volumeDrag;
function showVolume(percent) {{
  document.getElementById('volumePercent').textContent = `${{percent}}%`;
}}
function reportedVolume() {{
  const volume = state.playback?.volume;
  return state.paired && Number.isInteger(volume) && volume >= 0 && volume <= 100 ? volume : null;
}}
function syncVolume(volume = reportedVolume()) {{
  const available = volume !== null && !outputSelector.disabled && !!volumeOutputKey(state.playback);
  const aboveLimit = available && volume > 60;
  volumeSlider.hidden = volumeDecrease.hidden = volumeIncrease.hidden = aboveLimit;
  volumeSlider.disabled = !available || aboveLimit;
  volumeDecrease.disabled = volumeSlider.disabled || volume === 0;
  volumeIncrease.disabled = volumeSlider.disabled || volume === 60;
  volumeReduce.hidden = volumeReduce.disabled = !aboveLimit;
  if (volumeSlider.disabled && volumeDrag) volumeDrag.cancelled = true;
  volumeSlider.value = available ? Math.min(60, volume) : 0;
  if (available) showVolume(volume);
  else document.getElementById('volumePercent').textContent = '—';
}}
function volumeOutputKey(playback) {{
  if (playback?.output_device_id) return `id:${{playback.output_device_id}}`;
  return playback?.output_device ? `name:${{playback.output_device}}` : '';
}}
function sendVolume(value, outputKey = volumeOutputKey(state.playback)) {{
  if (outputKey) cmd('set_volume', {{value, output_key:outputKey}});
}}
volumeSlider.addEventListener('pointerdown', event => {{
  if (!event.isPrimary || event.button !== 0) return;
  volumeDrag = {{pointerId:event.pointerId, output:volumeOutputKey(state.playback), cancelled:false}};
}});
function finishVolumeDrag(event) {{
  const drag = volumeDrag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  if (event.type === 'pointercancel') drag.cancelled = true;
  /* The native change event may run after pointerup in the same gesture. */
  setTimeout(() => {{
    if (volumeDrag !== drag) return;
    volumeDrag = undefined;
    if (drag.cancelled) syncVolume();
  }}, 0);
}}
window.addEventListener('pointerup', finishVolumeDrag);
window.addEventListener('pointercancel', finishVolumeDrag);
volumeSlider.addEventListener('input', () => {{
  if (volumeDrag?.cancelled) syncVolume();
  else showVolume(volumeSlider.value);
}});
volumeSlider.addEventListener('change', () => {{
  if (volumeSlider.disabled || volumeDrag?.cancelled) syncVolume();
  else sendVolume(Number(volumeSlider.value), volumeDrag?.output);
}});
function adjustVolume(delta) {{
  const current = Number(volumeSlider.value);
  const value = Math.max(0, Math.min(60, current + delta));
  if (!volumeSlider.disabled && value !== current) setVolume(value);
}}
function reduceVolume() {{
  if (volumeReduce.disabled) return;
  volumeReduce.disabled = true;
  setVolume(60);
}}
function setVolume(value) {{
  volumeSlider.value = value;
  showVolume(value);
  sendVolume(value);
}}
function diagnosticsHtml(item) {{
  const status = escapeHtml(item.status || 'unknown');
  return `<div class="diag"><div><div class="diag-name">${{escapeHtml(item.name || '-')}}</div><div class="diag-detail">${{escapeHtml(item.detail || '')}}</div></div><span class="chip ${{status}}">${{status}}</span></div>`;
}}
function render(data) {{
  state = data;
  translateStatic();
  const playback = data.playback || {{}};
  document.getElementById('statusDot').classList.toggle('ok', !!data.backend_available);
  document.getElementById('statusText').textContent = data.status_text || (data.paired ? t('connected') : t('not_paired'));
  document.getElementById('title').textContent = playback.title || t('nothing_playing');
  document.getElementById('artist').textContent = playback.artist || '';
  document.getElementById('art').src = playback.image_url || '';
  const volume = reportedVolume();
  if (volumeDrag && (volume === null || volume > 60 || volumeDrag.output !== volumeOutputKey(playback))) {{
    volumeDrag.cancelled = true;
  }}
  if (!volumeDrag || volumeDrag.cancelled) syncVolume(volume);
  document.getElementById('playButton').textContent = playback.is_playing ? '⏸' : '▶';
  document.getElementById('shuffleButton').classList.toggle('active', !!playback.shuffle);
  const repeat = document.getElementById('repeatButton');
  const repeatTrack = playback.repeat_state === 'track';
  const repeatContext = playback.repeat_state === 'context';
  repeat.classList.toggle('active', repeatTrack || repeatContext);
  repeat.textContent = repeatTrack ? '↻¹' : '↻';
  repeat.title = t(repeatTrack ? 'repeat_one' : repeatContext ? 'repeat_context' : 'repeat_off');
  repeat.setAttribute('aria-label', repeat.title);
  renderOutputs(playback);
  renderMediaList('queue', data.queue || [], 'play_context_at', 'empty_queue');
  renderMediaList('playlists', data.playlists || [], 'start_playlist', 'empty_playlists');
  document.getElementById('language').value = data.settings?.language_follows_system ? 'system' : data.settings?.language || 'en';
  document.getElementById('logLevel').value = data.settings?.log_level || 'OFF';
  document.getElementById('brightness').value = data.settings?.screen_brightness_percent || 100;
  document.getElementById('timeout').value = String(data.settings?.screen_timeout_seconds ?? 120);
  document.getElementById('websocketFastPath').checked = data.settings?.websocket_fast_path_enabled !== false;
  document.getElementById('about').innerHTML = Object.entries(data.about || {{}}).map(([k,v]) => `<div class="row"><span class="key">${{escapeHtml(k)}}</span><span class="value">${{escapeHtml(v || '-')}}</span></div>`).join('');
  document.getElementById('diagnostics').innerHTML = (data.diagnostics || []).length ? data.diagnostics.map(diagnosticsHtml).join('') : `<div class="sub">${{t('no_diagnostics')}}</div>`;
  const logsOff = document.getElementById('logLevel').value === 'OFF';
  document.getElementById('logSection').hidden = logsOff;
  renderLogs(logsOff ? '' : (data.logs || ''), logsOff);
}}
function renderOutputs(playback) {{
  const outputs = outputSelector;
  const selectedOutput = playback.output_device;
  const choices = playback.output_choices?.length ? playback.output_choices
    : (playback.output_devices || []).map(name => ({{name,value:name}}));
  const matchingNames = choices.filter(choice => choice.name === selectedOutput);
  const matchingId = choices.find(choice => choice.value === playback.output_device_id);
  const confirmedOutput = matchingId?.value || (matchingNames.length === 1
    && (!playback.output_device_id || matchingNames[0].value === selectedOutput) ? matchingNames[0].value : '');
  outputs.dataset.confirmedOutput = confirmedOutput;
  const inventory = JSON.stringify([t('none'), choices]);
  if (outputs.dataset.inventory !== inventory) {{
    outputs.replaceChildren();
    const none = document.createElement('option');
    none.value = ''; none.textContent = t('none');
    outputs.appendChild(none);
    for (const choice of choices) {{
      const option = document.createElement('option');
      const duplicateName = choices.some(other => other.name === choice.name && other.value !== choice.value);
      option.value = choice.value;
      option.textContent = duplicateName ? choice.name + ' · ' + choice.value : choice.name;
      outputs.appendChild(option);
    }}
    outputs.dataset.inventory = inventory;
  }}
  if (!outputs.disabled && outputs.value !== confirmedOutput) outputs.value = confirmedOutput;
}}
async function refreshAll(showBusy=false) {{
  if (showBusy) setBusy('refreshButton', true, t('refreshing'));
  try {{
    await readPortalState(state.settings?.log_level === 'OFF' ? '' : 'logs');
    if (state.paired && state.backend_available) {{
      const results = await Promise.allSettled([refreshMedia('queue'), refreshMedia('playlists')]);
      if (showBusy) {{
        const failures = ['queue_update_failed', 'playlists_update_failed'].filter((_, index) => results[index].status === 'rejected');
        toast(failures.length ? failures.map(t).join(' · ') : t('refreshed'));
      }}
    }} else if (showBusy) toast(t('refreshed'));
  }}
  catch (err) {{ toast(`${{t('status_failed')}}: ${{err.message}}`); }}
  finally {{ if (showBusy) setBusy('refreshButton', false); }}
}}
async function refreshLogs(showBusy=false) {{
  if (state.settings?.log_level === 'OFF') return;
  if (showBusy) setBusy('logsRefreshButton', true, t('refreshing'));
  try {{
    const data = await api('/api/portal/logs');
    if (state.settings?.log_level === 'OFF' || !data.enabled) return;
    renderLogs(data.logs || '', true);
    if (showBusy) toast(t('logs_refreshed'));
  }}
  catch (err) {{ toast(`${{t('logs_failed')}}: ${{err.message}}`); }}
  finally {{ if (showBusy) setBusy('logsRefreshButton', false, t('refresh_logs')); }}
}}
async function copyLogs() {{
  if (state.settings?.log_level === 'OFF') return;
  const logs = document.getElementById('logs');
  const text = logs.textContent || '';
  try {{
    if (navigator.clipboard && window.isSecureContext) {{
      await navigator.clipboard.writeText(text);
    }} else {{
      const selection = window.getSelection();
      const anchor = selection.anchorNode;
      const anchorOffset = selection.anchorOffset;
      const focus = selection.focusNode;
      const focusOffset = selection.focusOffset;
      const range = document.createRange();
      range.selectNodeContents(logs);
      selection.removeAllRanges();
      selection.addRange(range);
      try {{
        if (!document.execCommand('copy')) throw new Error(t('copy_failed'));
      }} finally {{
        selection.removeAllRanges();
        if (anchor && focus) selection.setBaseAndExtent(anchor, anchorOffset, focus, focusOffset);
      }}
    }}
    toast(t('copied'));
  }} catch (err) {{
    toast(t('copy_failed'));
  }}
}}
let portalRefreshTimer = null;
function updatePortalRefresh() {{
  if (portalRefreshTimer !== null) {{
    clearInterval(portalRefreshTimer);
    portalRefreshTimer = null;
  }}
  if (document.hidden) return;
  refreshAll();
  portalRefreshTimer = setInterval(refreshAll, 15000);
}}
gameReset();
gameVisibility.observe(gameSurface);
document.addEventListener('visibilitychange', updatePortalRefresh);
updatePortalRefresh();
</script>
</body>
</html>
"""
    # Minify the markup before expanding the embedded PNGs into base64.
    page = _minify_html(html).encode("utf-8")
    assets = files("djconnect_pi.qml")
    for name in ("brand-mark-32.png", "brand-wordmark-primary-dark.png", "brand-wordmark-compact-dark.png"):
        image = base64.b64encode(assets.joinpath(name).read_bytes())
        page = page.replace(f'="{name}"'.encode("ascii"), b'="data:image/png;base64,' + image + b'"')
    return page


def _minify_html(html: str) -> str:
    html = re.sub(r">\s+<", "><", html)
    html = re.sub(r"\s{2,}", " ", html)
    html = re.sub(r"\s*([{}:;,>])\s*", r"\1", html)
    html = re.sub(r"\s*([=])\s*", r"\1", html)
    return html.strip()
