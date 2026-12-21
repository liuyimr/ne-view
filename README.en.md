# NE-View · Industrial Dashboard

<p align="center"><img src="docs/images/logo-banner.png" alt="NEWE" width="380"></p>

<p align="center">
  <img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="license">
  <img src="https://img.shields.io/badge/python-3.13-3776AB.svg" alt="python">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey.svg" alt="platform">
  <img src="https://img.shields.io/badge/vue-3-42b883.svg" alt="vue">
</p>

<p align="center"><a href="README.md">中文</a> · <b>English</b></p>

A field-ready industrial dashboard: **drag-and-drop HMI editor + widget events + multi-screen pages + web admin console + write-with-audit**.
Python + FastAPI on the back end, plain static Vue 3 + ECharts on the front end — no npm, no build step, no Docker, no database server.

- **Copy and run**: the portable package ships its own Python runtime. Double-click `start.bat` — nothing to install, no internet needed.
- **Drag and draw**: a real 1920×1080 canvas, drag widgets from the library, resize with 8 handles, snapping guides, undo/redo, multi-screen paging and auto-rotation — plus layers, groups, locking and multi-select alignment.
- **Start from a template**: pump station / compressed air / power & energy screens, generated in one click with tags auto-matched by unit and name.
- **Screen wizard**: scene → devices → binding preview → whole screen in three steps; an AI-written screen spec can also be validated and imported (no API key, no network).
- **Actually control**: write set-points straight from the dashboard; every write is recorded in an audit table (who, when, which tag, value written, value read back). Any widget can carry a click / press / release action chain — write, pulse, hold, navigate, show/hide, dialog, run script — all picked from the UI.
- **See problems early**: threshold rules colour or blink a widget, plus alarm delay and deadband (no chatter), alarm sound and spoken alarms, acknowledge and time-limited shelving, and a phone-friendly portrait view for on-call duty.
- **Push alarms out**: WeCom / DingTalk / e-mail channels, merge multiple alarms inside a 60-second window, escalate unacknowledged alarms after 15 minutes, with a quiet-hours window.
- **Derived tags**: a tag can be a calculated point — write one formula (yield × load, pressure margin, unit conversion) and it is ordered by dependency, recorded in history and can carry alarms.
- **Tags without typing**: export tags to CSV, import back with a create/update/skip preview, and apply point templates (Modbus meter, S7-200 SMART line, temperature/humidity transmitter) or create a whole device from one.
- **Screens that react**: each widget takes optional expressions for visibility, colour and text — `tag("MotorTemp") > 75 ? "#f43f5e" : "#22d3ee"` — no scripting needed; screens also accept URL parameters (`?p.dev=Line3`) so one layout serves many machines.
- **Small scripts when you need them**: NE Script (a restricted Python subset) runs on a timer, on tag change, on a new alarm or at start-up, in its own subprocess with a hard 6-second timeout and full write audit.
- **No address memorising**: when adding a tag, click the `?` next to the address field to see the address formats for that driver (`40001` / `DB1.DBD0` / `D100` / `ns=2;s=...`), pick one and it is filled in — with the usual field pitfalls listed.

![Dashboard](docs/images/大屏.png)

---

## 1. Quick start

### Option A — portable package (recommended, zero dependencies)

1. Download `ne-view-v1.6.0-win64.zip` from [Releases](../../releases/latest) (~29 MB, Python runtime included).
2. Extract the **whole folder** anywhere.
3. Double-click `start.bat`, then open `http://127.0.0.1:8000/`.

Default account `admin` / `admin123` — change it under *Settings → Change password* right after the first login.

### Option B — run from source

Requires **Python 3.10+** (3.13 recommended):

```bat
git clone <this repo> ne-view
cd ne-view
install.bat            :: creates .venv and installs deps offline
start.bat 8000
```

Linux / macOS:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt
python backend/run.py 8000
```

| Entry | URL | Purpose |
| --- | --- | --- |
| Dashboard | `/` | viewer, `?screen=2` for the second screen |
| Editor | `/editor` | drag-and-drop layout editor |
| Screen wizard | `/wizard` | three-step screen builder, or paste an AI-generated spec |
| Admin | `/admin` | devices, tags, alarms, audit log, settings |
| Health | `/health` | liveness probe |

> Repo: <https://github.com/liuyimr/ne-view> · Please use [Issues](../../issues) for bugs · Report security problems by email (see [SECURITY.md](SECURITY.md))

## 2. Features

- **Widget library**: value card, trend chart, gauge, donut, bar chart, data table, status lamp, alarm list, control widget, text heading, plus **push button / indicator lamp / device faceplate**.
- **Control elements**: buttons toggle, set, reset, jog (pulse) or open a set-point dialog, with two labels, colour and a confirm step; lamps map a tag value to 2–4 colour/text states (optional blink, grey "bad quality"); a faceplate bundles run/fault lamps, start / stop / reset and auto/manual. Start/stop use a **server-side pulse** — write 1, the server writes 0 after N ms, so a dropped browser cannot leave an output energised. Elements grey out with the reason when the device is offline or the account lacks write permission.

![Control elements](docs/images/大屏-操作元件.png)
- **Widget events**: attach a click / press / release action chain to any widget — write, pulse, hold (jog), navigate, show/hide, open URL, delay, speech, toast, confirm, run script. All picked from the UI, no code; write-type actions run on the server and are audited.
- **Editor**: pixel positioning, 6px snapping, alignment guides, 8-way resize, arrow-key nudge, `Ctrl+D` duplicate, `Ctrl+Z/Y` undo/redo, `Ctrl+S` save, one-click preview.
- **Layers & groups**: layer list with hide / lock / reorder, `Ctrl`-click to multi-select, `Ctrl+G` to group, six-way align and distribute.
- **Threshold rules**: `>=` `>` `<=` `<` `==` per widget, recolour or blink on hit, one-click presets (high / warning / low).
- **Multi-screen**: create / duplicate / rename / delete, bottom pager bar, `←` `→` / `PageUp` `PageDown` paging, `Home` `End`, per-screen carousel interval.
- **Templates**: pump station, air compressor, power & energy — 12 widgets each, tags matched by unit + keyword, unmatched slots left empty.
- **Tag templates & CSV**: export all tags to CSV (BOM so Excel opens it cleanly), import with a create / update / skip preview before anything is written; three built-in point templates (Modbus meter, S7-200 SMART line, temperature/humidity transmitter) can be applied to an existing device or used to create a new one.
- **Calculated tags**: pick "calculated point" as the tag type and give it a formula — `round(tag("Line1.S7-1500.Yield") * tag("Line1.S7-1500.Load") / 100, 1)`; dependencies are ordered automatically, values go to history and can raise alarms. Same syntax as widget expressions.

![Tag templates](docs/images/后台-点位模板.jpg)
- **Alarms**: four thresholds (HH / H / L / LL) plus **delay / deadband / priority**, live alarm bar, searchable history, optional alarm sound and **spoken alarms** (browser TTS); every alarm can be **acknowledged** (records who) or **shelved** for a limited time with a mandatory reason.
- **Alarm push**: WeCom bot / DingTalk bot (with sign secret) / e-mail (SMTP, SSL, multiple recipients); set the minimum level, merge window, unacknowledged escalation, push-on-clear and quiet hours; the last 2000 sends are listed in the console.
- **Screen parameters**: `/screen=A&p.dev=Line3` with `param("dev")` in expressions, and a navigate action that can carry live values (`dev=tag("Air compressor 2.Pressure")`) — one layout serves many machines.
- **Mobile**: the same URL switches to a portrait list view on phones (`?mobile=1` to force), with write, alarm view and acknowledge.
- **Roles**: admin / engineer / operator, enforced in both menu and API; configuration needs engineer+, user management is admin-only; each screen can also limit its **visible roles**.
- **Diagnostics**: per-device reads, errors, success rate, average/max latency, last error and database size, with a one-click driver restart.
- **History**: sampled into SQLite, trend playback in admin (primary tag plus up to 3 comparison tags — 4 curves; the compare API accepts up to 6 tags, with CSV export), auto-purge by age (30 days default, configurable), single-file database.

![Trend comparison](docs/images/后台-趋势对比.jpg)
- **Write + audit**: login on the dashboard, write is read back immediately, both success and failure are logged, CSV export.
- **Ops**: JSON config export/import, driver self-test (`backend/selftest.py`), autostart scripts, whole-folder migration.

## 3. Supported devices

| Driver | Devices | Address examples |
| --- | --- | --- |
| Siemens S7 | S7-200 SMART / 300 / 400 / 1200 / 1500 | `DB1.DBD0` `DB1.DBW2` `DB1.DBX4.0` `MW10` `VW100` (200 SMART) |
| Mitsubishi MC | FX5U / Q / L / iQ-R (3E binary frame) | `D100` `M100` `X0` `W1A` `D1A0` |
| Omron FINS | CJ / CS / CP / NJ (TCP 9600, UDP optional) | `D100` `D100.3` `W1.02` `CIO100` `H10` |
| Modbus TCP | PLCs, meters, VFDs, gateways (502) | `40001` `30001` `00001` `HR10` |
| Modbus RTU | RS-485 / RS-232 devices (USB adapters fine) | same as above |
| OPC UA | PLCs with OPC UA, CODESYS, BMS gateways | `ns=2;s=Channel1.Device1.Temp` |
| MQTT | IoT gateways, sensors, your own broker (3.1.1, stdlib only) | `plant/line1/temp` `plant/line1/data\|json:temp` `plant/+/temp` |
| Simulator | Commission the UI without hardware | `sine(68,14,120)` `const(1)` `bool(0.85)` |

Drivers are **plugins**: add one module under `backend/app/drivers/` plus one registration line — the engine, admin forms and front end stay untouched.

**Protocol-level optimisations**: Mitsubishi groups reads per device type (32 D registers in 1–2 frames), Omron merges adjacent words (gap ≤16, block ≤128), Siemens merges contiguous DB blocks, Modbus batches per register type (≤125 per frame).

Check the link before blaming the network — the self-test spins up **local simulated Modbus / S7 / Mitsubishi MC / Omron FINS / OPC UA servers** and does real reads and writes:

```bat
cd backend
..\runtime\python.exe -u selftest.py
```

## 4. Editor and multi-screen

### Screen wizard (`/wizard`)

Three steps: **pick a scene → pick data sources → confirm**. Binding only looks at the devices you tick, and every widget shows which tag it landed on.

1. Pick a template (pump / compressed air / power / blank) and fill in the screen name, title and subtitle;
2. Tick the devices to show (none ticked = all devices); the right panel lists bound tags and what is still unmatched;
3. Preview the full 1920×1080 layout, then hit **Generate** — the editor opens with the screen ready.

![Wizard - pick a scene](docs/images/向导-选场景.jpg)

![Wizard - binding preview](docs/images/向导-绑定预览.jpg)

![Wizard - confirm](docs/images/向导-确认生成.jpg)

The **Paste JSON** tab turns a screen spec into a screen: copy the built-in prompt (it already contains your tag list), paste it into any LLM (Doubao, DeepSeek, ChatGPT, local Ollama — your choice), then paste the JSON back. **No API key, no outbound network.** Widget types are whitelisted, coordinates are clamped, tags can be referenced by name or ID, and bad input is reported instead of saved.

![Wizard - paste JSON](docs/images/向导-粘贴JSON.jpg)

API: `POST /api/wizard/preview`, `POST /api/wizard/create`, `POST /api/screens/from-spec` (`dry_run` validates only), `GET /api/wizard/ai-prompt`.

![Editor](docs/images/编辑器.png)

| Action | How |
| --- | --- |
| Add widget | Drag a card from the library into the canvas (or click it to drop in the centre) |
| Move / snap | Drag; nearby widgets snap with cyan guides |
| Resize | Drag any of the 8 handles |
| Nudge | Arrow keys 1px, `Shift` + arrows 10px |
| Multi-select | `Ctrl` / `Shift` + click; clicking a grouped widget selects the whole group |
| Group | `Ctrl+G` to group, `Ctrl+Shift+G` to ungroup |
| Lock / hide | `Ctrl+L` locks against accidental drags; the eye icon hides it on the dashboard (still editable, shown translucent) |
| Align / distribute | With several selected: left/centre/right, top/middle/bottom, horizontal/vertical distribute |
| Duplicate / delete | `Ctrl+D` / `Delete` |
| Undo / redo | `Ctrl+Z` / `Ctrl+Y` (80 steps) |
| Save / preview | `Ctrl+S`; *Preview* opens the real screen in a new window |

Pin one screen on a player with `http://IP:8000/?screen=2`.

![Second screen](docs/images/大屏-第二屏.png)

## 5. Writing values, events and the audit trail

1. Mark the tag **writable** in *Tags* (BOOL becomes a switch, numeric becomes a *Set* button). To restrict who may write it, tick the allowed roles — leaving them empty means every signed-in role, and admin can always write.
2. Log in from the dashboard (optional 30-day remember).
3. The value is read back and compared with the requested target; repeating a write of the same value is still a success, not an error.
4. If the device is offline / in error / disabled, writes and pulses are rejected with `409` and a reason; a role violation returns `403`. Both are written to the audit table.

![Write](docs/images/大屏-写值.png)

The audit table (*Admin → Operation log*) stores login success/failure, writes and event actions, pulse/hold operations, script runs and configuration changes: user, IP, tag, device, value written, value read back, timestamp and message. 180-day retention, filters, UTF-8 BOM CSV export. Both viewing and export require engineer or admin.

![Audit log](docs/images/后台-操作日志.png)

> `POST /api/tags/{id}/write` requires a token and a writable tag. Polling and writing use separate connections, so a write never breaks the trend. Start / stop / reset on buttons and faceplates use `POST /api/tags/{id}/pulse` (`{value, ms}`, 100–10000 ms) and the server resets the output when the time is up. Widget events use `POST /api/screen/{screen_id}/event` (`{widget_id, event, dry_run}`); hold uses `POST /api/tags/{id}/hold`, `/hold/heartbeat` and `/hold/release`.

### Roles

| Role | Allowed | Notes |
| --- | --- | --- |
| admin | everything + user management | at least one must remain; you cannot delete yourself |
| engineer | devices / tags / screens / settings, restart drivers, write | the usual commissioning account |
| operator | view dashboard, alarms, history, write | menus and APIs both restricted, configuration is blocked |

*Admin → Users* lets you add accounts, change roles and reset passwords, and shows each account's last login. Menus are hidden by role **and** the API checks again (`403`), so it is not just a UI curtain. Deleting an account, changing its role or resetting its password revokes its old tokens immediately; changing your own password requires a new login. Change `admin/admin123` before going live — a reminder is shown while the default password is still in use.

### Widget events (click / press / release)

Select a widget in the editor, open **Events** at the bottom of the property panel, and attach a declarative action chain to any of the three events. No code needed — pick an action, fill the parameters.

| Action | What it does | Notes |
| --- | --- | --- |
| Write / Pulse | write a value; pulse resets after N ms | executed on the server, always audited |
| Hold (jog) | output stays 1 while pressed, 0 on release | safe on release, page switch, browser close |
| Release | end the hold session | second line of defence with the server deadman |
| Navigate / Show / Hide | screen switching and visibility | executed in the browser |
| Open URL | reports, camera pages | `http(s)://` or same-origin paths only |
| Delay | wait between actions | ≤5 s per chain in total |
| Beep / Speech / Toast | on-site feedback | speech uses the browser TTS |
| Confirm | confirmation dialog first | put it at the head of the chain |
| Run script | trigger a NE Script | engineer or above |

> **Safety boundary**: write-type actions run **only on the server**, exactly like a manual write — the same "tag writable + write role + device online" checks apply and every write is audited. The browser never gets a bypass. A chain is limited to 10 actions (max 5 writes), and the same user, widget and event can only fire once per 500 ms.

![Editor events](docs/images/编辑器-事件面板.png)

**Hold** fits jog-style outputs (a cylinder, a conveyor) that must stop the moment the operator lets go: the page sends a heartbeat every 800 ms, and the server writes 0 after 2.5 s without one (60 s maximum per hold). A manual write or pulse takes over immediately.

### Alarm acknowledge, shelve, delay and deadband

- **Delay**: the condition must hold for N seconds before the alarm fires, so short spikes are ignored.
- **Deadband**: a high alarm clears at `high - deadband`, a low alarm at `low + deadband`, so the value doesn't chatter around the threshold.
- **Priority**: high-high / low-low are P1, high is P2, low is P3; lists are sorted by priority.
- **Acknowledge**: records who acknowledged and when, for shift handover.
- **Shelve**: 1–240 minutes with a **mandatory reason**; no sound, no speech while shelved, auto-restored when it expires.

![Alarm acknowledge and shelve](docs/images/大屏-报警确认.png)

> APIs: `POST /api/alarms/{id}/ack`, `POST /api/alarms/{id}/shelve` (`{minutes, reason}`), `POST /api/alarms/{id}/unshelve`, `GET /api/alarms?active=1`. The **Voice** button in the dashboard header toggles spoken alarms (browser TTS, no cloud service required).

### Alarm push (WeCom / DingTalk / e-mail)

Admin → Settings → *Alarm push*: an overall switch and minimum level, a merge window (default 60 s, so a burst of alarms becomes one message), unacknowledged escalation (default 15 min, pushed once with an "unacknowledged" mark), push-on-clear, and quiet hours. Each channel (WeCom bot, DingTalk bot with optional sign secret, SMTP mail with SSL and multiple recipients) has its own switch and a **Test** button.

Secrets are stored on the server and echoed back as `******`; sending happens on a background worker so polling is never blocked, and every send (success or failure) lands in the send log (last 2000 rows).

![Alarm push settings](docs/images/后台-报警推送.jpg)

![Push send log](docs/images/后台-推送记录.jpg)

### Screen parameters

`/?screen=A&p.dev=Line3&p.line=2` — read them in expressions with `param("dev")`, e.g. a title `param("dev") + " board"`. A navigate action can carry parameters too (`dev=Line1`, or `dev=tag("Air compressor 2.Discharge pressure")` to pass a live value). Paging and auto-rotation clear the parameters so the context of one machine never leaks into the next screen; the login token and business parameters are independent.

### Per-screen visibility

Each screen can be limited to: everyone / signed-in users / engineers and admins / admins only. Screens you may not see are dropped from the pager, a direct `?screen=` link falls back to the first visible screen, and the API returns `403`. Admins and engineers always see every screen, so you can't lock yourself out.

## 6. Scripts and expressions

Two complementary tools: **expressions** make the screen follow the data, **scripts** run logic automatically. Neither needs anything extra installed.

### 6.1 Widget expressions (start here)

At the bottom of the editor's property panel, three optional fields — leave empty to disable:

| Field | What it does | Example |
| --- | --- | --- |
| Visible when | widget shows only if the result is truthy | `tag("MotorTemp") > 75` |
| Colour | returns a colour string; priority is expression → threshold rule → fixed colour | `tag("MotorTemp") > 75 ? "#f43f5e" : "#22d3ee"` |
| Text | content of a text widget | `tag("RunState") == 1 ? "Auto" : "Stopped"` |

Write a tag as `tag("TagName")`, or `Device/TagName` when names repeat. Operators `+ - * / %`, comparisons, `&& || !`, ternary `?:`; functions `tag online now timestamp abs min max round int float len`. The **Validate** button reports syntax errors with a character position.

Expressions are evaluated by a small hand-written parser (`web/js/expr.js`) — **no `eval`, no assignment, no property or global access**, so neither the editor nor the browser can run arbitrary code.

![Editor expressions](docs/images/编辑器-表达式.jpg)

### 6.2 Calculated tags (store a formula as a tag)

Set the tag type to "calculated point" and write one formula. It behaves like any other tag — bindable, recorded in history, able to raise alarms — but has no device address: the server computes the value.

```text
round(tag("Line1 · S7-1500.Yield") * tag("Line1 · S7-1500.Load") / 100, 1)   yield × load → overall efficiency
round(0.85 - tag("Air compressor 2 · FX5U.Discharge pressure"), 3)          pressure margin
tag("Line1 · S7-1500.Spindle speed") > 0 && online("Line1 · S7-1500") ? "Run" : "Stop"
```

- The shared whitelist parser supports `tag("Device.Tag")`, `online()` and common maths functions. `param()` is only for dashboard widget expressions, **not global calculated tags**, which have no page context. Text results are supported.
- The engine recomputes every 0.5 s in dependency order, so A → B → C chains resolve automatically and a **circular reference is reported as an error**.
- The editor's **Validate** button shows where a syntax error is, which tags the formula references and whether they are online; the **Formula** help popup has five one-click examples.
- Formulas are capped at 500 characters and evaluated by a whitelist interpreter — never `eval`.

![Calculated tags](docs/images/后台-计算点位.jpg)

### 6.3 Scripts (Admin → Scripts)

![Script list](docs/images/后台-脚本.jpg)

- **Triggers**: once at start-up / on a timer (1 s to 24 h) / on a tag change (rising, falling, any, with a 1-second cooldown) / on a new alarm.
- **Examples**: five ready-to-edit templates — high-temperature interlock, hourly production snapshot, night shutdown, device-offline check, start-up initialisation.
- **NE Script**: a safe Python subset with `read/tag(tag, default)`, `write(tag, value)`, `log(...)`, `online(device)`, `now()`, `timestamp()`, plus `abs/min/max/round/int/float/str/bool/len/sorted/sum/range` and normal `if/for/while`, lists and dicts.
- **Guard rails**: every run is a separate subprocess that is **killed after 6 seconds**; an AST whitelist rejects `import`, file, network and attribute access, `lambda/def/class`; at most 50 writes and 200 log lines per run.
- **Same rules as buttons**: the target tag must be writable, the current role must be allowed, the device must be online — and both success and failure are audited (`kind=script`, user `script:<name>`).
- **Dry run**: run once without writing, check the log and the write list, then run with writes or enable it.

```python
# High-temperature interlock
t = read("MotorTemp", 0)
if t > 75:
    write("StandbyFan", 1)
    log("temp", t, "interlocked")
```

![Script editor](docs/images/后台-脚本编辑.jpg)

> API: `GET/POST /api/scripts`, `PUT/DELETE /api/scripts/{id}`, `POST /api/scripts/{id}/run`, `POST /api/scripts/validate`, `GET /api/scripts/logs`. Editing scripts needs engineer or admin; operators do not see the menu.

## 7. Layout

```
ne-view\
├─ start.bat / install.bat        launcher / environment check
├─ runtime\                       portable Python 3.13 (release package only, not in git)
├─ backend\                       run.py, selftest.py (8 protocol checks), regression.py (15 isolated HTTP checks),
│                                 app\ (main/api/engine/events/scripts/wizard/templates/db/security/drivers + calc/tagio/notify)
├─ web\                           static front end (index / editor / admin), vendor\, img\
├─ data\                          runtime data (auto-created, not in git)
│  ├─ ned.db                      config + history + alarms + audit
│  ├─ secret.key                  token signing key (generated on first run)
│  └─ backups\                    automatic pre-restore JSON backups
└─ docs\                          integration notes and screenshots
```

Everything lives in `data/ned.db` — **copy the whole folder for a full migration**, including the signing key and pre-restore backups. *Settings → Backup & restore* exports config JSON v2 containing all screens, widgets, devices, physical/calculated tags, scripts, custom tag templates and system settings. Users, history, alarms and operation logs are excluded. Restore first saves the current config, then replaces it in one transaction; failure rolls everything back, and new IDs are remapped through widget bindings, faceplate slots and event actions.

> **Keep backup files private**: config JSON may contain device/OPC UA passwords, SMTP passwords, WeCom/DingTalk webhooks or signing secrets. Do not upload it to public issues, shared drives or source control. Dashboards already open in a browser hot-reload after editor/admin layout saves; no manual refresh is needed.

## 8. Configuration

Port: `start.bat 8080`. Environment variables (all optional):

| Variable | Default | Meaning |
| --- | --- | --- |
| `NED_PORT` | 8000 | listen port |
| `NED_HOST` | 0.0.0.0 | bind address (use 127.0.0.1 for local only) |
| `NED_DATA_DIR` | `data/` | data directory |
| `NED_TOKEN_TTL` | 86400 | token lifetime in seconds |

## 9. FAQ

| Symptom | Fix |
| --- | --- |
| Batch file closes instantly | Run it from a cmd window to see the error; make sure `runtime\` (package) or `.venv\` (source) exists |
| Port 8000 in use | The server walks up to 8001, 8002… and prints the real address; or pass a port |
| Device stays offline | Use *Test connection* in admin, then check the PLC-side settings in `docs/技术方案与现场对接.md` |
| Wrong Modbus values | Off-by-one base (`40001` vs `HR0`), wrong data type (32-bit needs int32/float32), try word order `low` |
| Mitsubishi no data | Enable SLMP / MC protocol in GX Works3, port 6000, 3E frame, binary |
| Omron no data | Enable FINS/TCP 9600 in the CPU Ethernet settings; align the host node with the PLC `da1` |
| Bars on the sides of the screen | Designed for 1920×1080 and scaled proportionally; use 1920×1080 + F11 |
| No alarm sound or speech | Browsers only allow audio after the page has been clicked once; speech also needs the **Voice** button in the header; shelved and acknowledged alarms stay silent |
| Hold output does not drop on release | The server writes 0 within 2.5 s; if it keeps output for 60 s, a reverse proxy is probably buffering the heartbeat `POST` |
| Forgot the password | Prefer another admin's *Users → Reset password*. If no admin can sign in, stop the service, back up the whole `data` folder, clear the `users` table with a SQLite tool, restart to recreate the default admin, then change its password immediately |

## 10. Contributing

- Open an issue first with the field setup (model, protocol, raw error) so it can be reproduced.
- Bug reports: version, `/api/system/info` output, the error from the audit log, self-test result.
- New drivers are welcome — see `backend/app/drivers/simulator.py` (shortest) and `modbus.py` (most complete).

## 11. License and disclaimer

Released under the **Apache License 2.0** — free for commercial use, keep the copyright and license notices. The names "NE", "新易科技" and "NEWE" and the logo are **not** covered by the license.
Third-party licenses: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). Security boundaries: [SECURITY.md](SECURITY.md).

> **Industrial warning**: this software is provided "as is", without warranty. A write changes real equipment state — verify interlocks, e-stops and permissions before going live. Built-in roles are coarse (who may configure, who may write), HTTPS is not enabled by default; **do not expose it to the public internet** — put Nginx or another TLS terminator in front if you need it.

---

**NEWE Studio (新易科技工作室)** · Liuyi · yimr@sohu.com · industrial automation / building intelligence / data visualisation