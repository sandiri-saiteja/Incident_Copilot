# Incident Copilot

Incident Copilot is a proposed voice-enabled assistant for on-call engineers and security analysts. It brings service alerts, deployments, and identity audit events into one incident timeline. It recommends the next read-only check, shows the evidence behind it, and uses Hindsight to recall which actions worked or failed in previous incidents.

- **Development directory** `D:\Brotherhood\incident-copilot`
- **Shared workspace** `D:\Brotherhood`
- **Project** HackwithHyderabad 4.0
- **Status** Local hackathon prototype. The demo uses synthetic incidents and simulated response actions.

This folder contains the Ultron interface, Guardian bridge and drill, Shield alerts, and Hindsight memory. Older preview paths in handover notes are historical. Run the combined app from this directory.

Ultron uses local OpenJarvis for conversations and requested brief explanations. See [Windows setup and isolation](#connect-local-openjarvis).

## Run automatic recovery on Windows

With dependencies installed, start one supervisor from the project root. It owns a separate loopback Notes API on port 8091. The dashboard runs on port 8080 unless PORT is set. Recovery is off by default.

```powershell
$env:NOTES_RECOVERY = "1"
.\.venv\Scripts\python.exe app.py
```

Open the dashboard and look for **Notes recovery**. The JSON status is at `/api/recovery/status`. From another PowerShell terminal in this folder, exercise the managed app with the default data directory and port.

```powershell
.\.venv\Scripts\python.exe -m backend.notes issue
$token = Read-Host "Paste the private bearer token"
$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod http://127.0.0.1:8091/notes -Headers $headers -Method Post -ContentType application/json -Body '{"text":"Keep this note"}'
Invoke-RestMethod http://127.0.0.1:8091/notes -Headers $headers
.\.venv\Scripts\python.exe -m backend.notes bad-setting
```

The last command deliberately breaks the Notes page size. Wait for **verified**, then run the same command again. Look for **Reused verified repair** and the recall source. A new incident gets a fresh ID. The supervisor checks the current setting again, restores the default only if invalid, then probes HTTP health. A missing match runs diagnosis again.

To exercise containment, use a disposable session. This permanently invalidates that session. Use the numeric ID printed by the issue command.

```powershell
$sessionId = Read-Host "Disposable session ID"
.\.venv\Scripts\python.exe -m backend.notes compromise --session $sessionId
```

The local command represents a trusted identity provider confirming compromise. Notes immediately denies the session, then the supervisor erases its token digest and verifies revocation. The old token should return HTTP 401. Other sessions still work. Notes is a shared local notebook. Keep it on loopback. It does not detect arbitrary intrusions. For a process exit, the supervisor restarts only its own child and checks the new PID and HTTP response. It never terminates an unrelated process or restarts a hung worker.

### Memory and interrupted repairs

The supervisor keeps checkpoints under `data/notes-recovery` and notes in `data/notes.sqlite`. If you set INCIDENT_DATA_DIR, pass the matching database path to the CLI with `--db`. After interruption, restart with the same settings. The worker checks whether the action already succeeded before retrying. Three unsuccessful attempts move the job to manual review. Correct the underlying condition and the supervisor clears the job after verification.

Configure HINDSIGHT_API_KEY, HINDSIGHT_BASE_URL and HINDSIGHT_BANK_ID in .env for cloud memory. The adapter sends the fixed repair description, incident identifier and scope, excluding note content, token, and session ID. Only a scoped fact matching a verified local receipt can skip diagnosis. Local memory works independently during outages. Failed cloud writes are queued for retry while the supervisor runs. Use one supervisor per data directory.

### Connect another application

Implement a trusted adapter like `backend/notes.py`. Supply a separate service, environment and checkpoint folder to `Recovery`. Each `Repair` needs a versioned pattern, stable local target ID, safe description, live precondition, diagnostic check, idempotent action and independent verification. Enumerate pending targets as well as newly detected faults on every poll. Change the pattern version when the fix changes. Keep all authorization and safety checks in the live precondition and action because repeated cases may skip diagnosis. Incoming alert text, chat and recalled text cannot supply executable commands.

## Run the demo on Windows

Use Python 3.10 or newer. From PowerShell, create an isolated environment and start the app.

```powershell
Set-Location 'D:\Brotherhood\incident-copilot'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:8080`. The default mode uses locally persisted demo memory and rules-based briefs. The browser can use its speech facilities when available. Every voice command has a text or button equivalent.

## Talk to Ultron

Click or tap the rendered amber structure to reveal the incident dashboard. Its rings, links, and particles are drawn live and follow the pointer. The opening glow follows the recorded voice. Browsers that require an activation for sound start the voice when you activate the structure. In the dashboard, type a question or click **Talk** in a browser that supports microphone input. **Speak replies** reads replies aloud after you interact with the page.

On the welcome screen, type a question or choose **Talk to Ultron** to ask about the latest alert without opening the dashboard. The core lights up while listening, checking evidence, or speaking. You can also say or type **Open the dashboard**. Microphone access starts when you choose to talk, and the site stops listening when you leave the welcome screen.

Try **Trigger checkout error** in the live monitor, then ask **Where did it happen?** and **Why?** Ultron looks up the observed alert and names the source and known cause. After an incident replay, you can ask what was contained, what to check, or what Hindsight recalled. The conversation reads incident evidence. Recovery and confirmation still use their own buttons.

### Connect local OpenJarvis

From the project folder with Ollama running and the model installed, run:

```powershell
.\.venv\Scripts\python.exe app.py
```

Visit [the dashboard](http://127.0.0.1:8080/) and check the conversation status. The first answer can take longer while Ollama loads the model. The opening orb answers time and date questions using the browser clock, including city time zones. Try "What time is it in London?" and "And in Hyderabad?" Other everyday questions use a separate local OpenJarvis conversation. Incident questions such as "What happened?" use live evidence. The dashboard defaults to **OpenJarvis with evidence** for the current alert or selected replay. Run `node tests/orb-intent.test.js` to check question routing. **Local OpenJarvis** has separate general chat history. **Incident evidence** uses deterministic answers. Use **New chat** to start a fresh browser session for conversations. The server keeps four completed turns per browser session and context, with a 30-minute idle expiry and a 256-context limit. Tabs sharing a cookie share a session. Restarting the app resets sessions.

The first replay brief and post-action updates use policy immediately. Click **Next check**, **Challenge** or **Handoff** for a local JSON explanation. The controls remain available while inference runs. Flask validates each response and displays policy alongside the explanation. Treat suggestions as advisory. A failure, invalid reply, or timeout uses labeled evidence in contextual mode and returns an explicit error in general chat. Recovery, alert processing, and Hindsight stay independent of inference.

#### Local configuration

Settings come from the backend environment or ignored project `.env`. Restart after changes. Never put keys in browser code. The private runtime starts through `python app.py`, which launches the installed interpreter using isolated imports. No package installation or desktop configuration change is required.

| Setting | Behavior |
| --- | --- |
| `OPENJARVIS_MODE` | Defaults to `private`. Use `off` for rules only or `external` for a separately secured loopback server. |
| `OPENJARVIS_PYTHON` | Defaults to `%LOCALAPPDATA%\OpenJarvis\src\.venv\Scripts\python.exe`. |
| `OPENJARVIS_MODEL` | Defaults to `qwen3.5:2b`. Use a locally installed Ollama model. |
| `OPENJARVIS_PRIVATE_PORT` | Defaults to 8011. The app creates a private bearer key in the process environment at each launch. Keep this port free. |
| `OPENJARVIS_PORT`, `OPENJARVIS_API_KEY` | External mode uses the supplied bearer key and port (default 8000). The base URL is fixed to loopback. |
| `OPENJARVIS_MEMORY_SECRET` | Optional secret of at least 32 characters for the backend knowledge adapter. Leave unset for normal operation. |

The existing desktop server on port 8000 reported an orchestrator, multiple engines and automatic memory injection during integration. The default private process uses the installed OpenJarvis API with only Ollama on 127.0.0.1:11434. It has no agent, tool executor, automatic memory service or cloud voice backend. It closes when the parent exits. External mode checks the configured model, Ollama engine, absence of an agent, and disabled automatic context injection. Use a dedicated external instance with automatic recording disabled. The existing desktop settings fail those checks.

#### Interfaces and verification

- `GET /api/assistant/status` reports local availability without returning secrets. The dashboard polls this endpoint. The client checks `/v1/info`, `/v1/models` and `/health`. It sends non-streaming requests to `POST /v1/chat/completions` with a 90-second read timeout. No tools are accepted. The local Flask endpoint expects JSON and the UI sends same-origin requests.
- `backend/intelligence.py` provides the client and disabled extension interfaces. Trusted backend code can construct `Knowledge(Jarvis.configured(), principal)` with an authenticated account ID and explicitly call `store` or `search`. The private SQLite file lives in the data directory. Search accepts query and top_k only, so the adapter checks exact application and keyed principal metadata before returning results. Unrelated hits can reduce recall. The dashboard has no user accounts and never automatically saves conversations as knowledge. Hindsight remains the recovery memory.
- The installed transcription route accepts multipart file, optional language and hotwords. Synthesis accepts JSON text, voice_id and speed. The desktop server reported faster-whisper and openai_tts. The application retains existing browser speech controls and makes no OpenJarvis speech calls. Browser speech processing depends on the browser. Approved tools are an interface only.
- Keep Flask and OpenJarvis on loopback. The existing Guardian USB bridge runs on the Windows host. There is no native mobile chat client here. For remote access use an authenticated HTTPS gateway with secure cookies and per-user authorization in front of the portal. Never forward the model port or send its key to a phone.
- To check the integration, trigger a checkout error and ask where it happened. Then request a follow-up, start a new chat and try an incident brief. If unavailable, check the installed interpreter, Ollama, model and port. Run `python -m pytest tests/test_openjarvis.py -q` for the offline contract tests.

## Try the live voice alert

1. In **Ultron live monitor**, click **Enable voice alerts**. This lets the browser speak from that tab. Turn on your speakers or headphones to hear it.
2. Click **Trigger checkout error**. The simulator makes a checkout request that actually returns HTTP 503. The open page receives the event immediately and announces it without requiring **Read aloud**.
3. The alert shows the observed time, the service and request that failed, and the simulator’s payment timeout. Other errors from Incident Copilot are shown with an unknown cause when the app has no evidence for one.

The monitor receives server errors from Incident Copilot and structured events from connected apps. The browser’s connection status shows whether it is listening. Live delivery runs independently of the incident replay and its memory and AI requests.

Open **Recent alerts** to review up to 50 events received by the current server process. Opening or refreshing the page restores this evidence silently. New alerts follow the voice toggle. **Copy latest alert** captures a text summary with the source, time, cause, and evidence for a handoff.

| Environment variable | Role |
| --- | --- |
| `HINDSIGHT_API_KEY` | Enables Hindsight Cloud. Set it in the ignored project `.env` or in your local environment. |
| `HINDSIGHT_BANK_ID` | Selects your Hindsight bank. The default is `incident-copilot-demo`. |
| `HINDSIGHT_BASE_URL` | Optional API base URL for an alternative deployment. Defaults to Hindsight Cloud. |
| `BRIEF_PROVIDER`, `GROQ_API_KEY` | Legacy cloud briefs require explicit `BRIEF_PROVIDER=groq` and a key. No cloud fallback is automatic. |
| `GROQ_MODEL` | Optionally selects the Groq model. |
| `INCIDENT_DATA_DIR` | Sets the local data directory. Defaults to `data` inside the project. |
| `ULTRON_INGEST_TOKEN` | Enables the local event intake. Set a random secret in the ignored `.env` for development. |
| `PORT` | Changes the loopback port from `8080`. |

## Connect an app you own

Send a JSON `POST` to `/api/live/report` with `Authorization: Bearer <token>` from a trusted service or a local test build. A successful request returns `202 Accepted` and displays the reported event in the live monitor. Include `service`, `location`, and `title`. Set `kind` to `security` for a denied-access event or use `error` for an app failure. `code`, `occurred_at`, `cause` and `evidence` are optional. An explicit timestamp needs a timezone. Send a short description using approved fields and keep credentials, personal information, and raw log contents at the source.

```json
{
  "kind": "security",
  "service": "Flutter test app",
  "location": "Protected test screen",
  "title": "Access denied",
  "cause": "The signed-in test account lacks access to this screen"
}
```

Keep the monitor on loopback for local testing. Use a development-only connection when testing a phone over USB. For a deployed app, have its trusted backend relay selected events to the monitor and keep the intake secret on the server. The live feed holds recent events in process memory. Reviewed replay outcomes use the existing Hindsight workflow.

## Connect Guardian incident sync diagnostics

NMS displays operational diagnostics from the main Guardian app's incident creation, timeline write and resolution paths. The **Guardian sync · Real app** badge distinguishes them from the separate access-denial test and the checkout simulation. The portal shows the operation, time, and a known failure category. The bridge forwards fixed text and never transfers Guardian incident rows, locations, contact details, account IDs, or raw exceptions. The sync diagnostics build also reports uncaught Flutter framework and root-isolate asynchronous errors, throttled per category for 30 seconds. The relay reads only the selected Android process. Native crashes, handled exceptions outside the instrumented operations and errors while disconnected can be missed.

The authenticated relay posts the operation, fixed reason and time to `/api/live/guardian-error`. The portal queues each distinct event in `data/guardian-errors.sqlite`. A background worker searches the Hindsight bank under guardian / android-diagnostics and the matching operation and reason before saving the new observation. Local memory covers outages. Failed cloud saves retry every minute. Error observations contain a suggested check. They do not establish a root cause or prove a repair. Guardian emergency actions and Supabase writes never wait for memory and the relay never replays a write.

Open the Guardian panel to see the latest error, save state and previous observation. With an unconfigured diagnostic build, tap **Check incident sync setup**, wait for the save state, then tap again to exercise recall. Ask Ultron "What does Hindsight remember about the Guardian error?" The existing controlled drill has separate memory. Restart the bridge after restarting the Android app because its process ID changes.

1. Open **Guardian Sync Diagnostics** on an authorized Android device. The debug APK package is `com.example.guardian.nmssync` and installs alongside the ordinary app and the existing lab build.
2. Open [the main NMS portal](http://127.0.0.1:8080/) and enter the dashboard. With USB debugging approved, run the bridge from the active NMS checkout. Use the same ignored `.env` that the running portal uses.

   ```powershell
   Set-Location 'D:\Brotherhood\incident-copilot'
   & 'D:\Brotherhood\incident-copilot\.venv\Scripts\python.exe' guardian_bridge.py --source sync --port 8080 --env-file 'D:\Brotherhood\incident-copilot\.env'
   ```

3. In Guardian, tap **Check incident sync setup**. With the checked-out app's placeholder Supabase settings, this produces a real configuration diagnostic. The dashboard labels it **Setup check**. The button performs no database write and triggers no emergency workflow. A configured build can report real write failures as they occur and displays **Sync failure** for those events. Use an authorized test project to verify live database behavior.

To build the separate debug APK from `C:\FlutterProjects\guardian`, use `$env:GUARDIAN_NMS_SYNC='1'` and run `flutter build apk --debug --no-pub --dart-define=GUARDIAN_NMS_SYNC=true`. The optional `GUARDIAN_SUPABASE_URL` and `GUARDIAN_SUPABASE_PUBLISHABLE_KEY` Dart defines configure an authorized Supabase project. The Flutter app accepts a client publishable key. Keep the relay token and any server credentials on the laptop.

### Run the controlled recovery drill

Open Guardian Sync Diagnostics on the authorized USB phone. Start the bridge in sync mode against the NMS instance running the drill routes. The dedicated desktop preview uses port 8084. The phone emits a heartbeat once a second while the diagnostics app is active, and the **Guardian app** panel updates on the same cadence. If the relay or phone goes away, the monitor marks it offline. Heartbeats stay out of the alert history.

Tap **Run recovery drill**. Guardian deliberately fails a write before saving a sample, then retries against a local test key and reads the saved value back. NMS displays the failure and verified recovery separately. The latest saved report includes the reason, fix, and both timestamps. The portal stores these synthetic reports in `guardian-drill.sqlite3` under its configured data directory. The drill uses no emergency controls and writes no Supabase data.

When Guardian verifies its retry, NMS queues the synthetic lesson in the same database transaction as the report. It uses the configured Hindsight bank and keeps a local agent-memory copy. The report shows which memory backend accepted the lesson. Ultron can answer **What do you remember about Guardian?** from this scoped memory. Heartbeats, rejected reports, and unverified failures never enter memory.

The Shield panel polls once per second for aggregate intake rejections. NMS records only bounded categories, known routes, HTTP status, timestamps and counts. Shield lessons use a separate Hindsight scope with a retention cooldown. Ultron can answer **What do you remember about blocked requests?** from that scope. Raw payloads and authentication headers are excluded.

## Demonstrate the Guardian access check on Android

The Guardian test build installs separately as **Guardian Security Check**. It uses two test roles and a sample record. The gate denies the Visitor role, allows the Reviewer role, and logs an event only when access is denied. The USB relay forwards that event from the test build's Android process. The intake token stays on the laptop.

1. Install `guardian-security-check.apk` from the Guardian build output. Connect your phone to the laptop with USB debugging enabled, approve the laptop on the phone, and open **Guardian Security Check**.
2. Open [Ultron](http://127.0.0.1:8081), click the glowing orb, and turn on **Enable voice alerts**. If the USB relay is off, run the following in PowerShell from the Incident Copilot project folder.

```powershell
.\.venv\Scripts\python.exe guardian_bridge.py
```

3. Leave **Visitor** selected and tap **Open test record**. Guardian shows the denial on the phone. Ultron shows and speaks the source, time, and reason. Switch to **Reviewer** and repeat to confirm the sample record opens without a denial.

To rebuild from `C:\FlutterProjects\guardian`, run the following in PowerShell. Flutter writes the APK to `build/app/outputs/flutter-apk/app-debug.apk`.

```powershell
$env:GUARDIAN_ULTRON_LAB = '1'
flutter build apk --debug --dart-define=GUARDIAN_ULTRON_LAB=true
```

## Set up Hindsight Cloud

1. In [Hindsight Cloud](https://ui.hindsight.ai), create a dedicated demo bank and copy its bank ID. In **Connect**, create an API key. Restrict the key to that bank where available. [Cloud setup guide](https://docs.hindsight.ai/cloud/getting-started/) [API keys](https://docs.hindsight.ai/cloud/api-keys/)
2. If the project has no `.env` file, copy `.env.example` to `.env`. Put the key and bank ID in the ignored `.env` file. Environment variables take precedence. Use the API URL shown in **Connect** if it differs from the template. [API connection guide](https://docs.hindsight.ai/cloud/api-integration/)
3. From the project folder, run `.\.venv\Scripts\python.exe check_hindsight.py`. This writes one synthetic setup record to the configured bank and verifies recall using its unique scope. The checker calls Cloud directly.
4. Start a fresh app process and look for **Hindsight** in the memory panel. Set `$env:PORT = '8081'` before launch if the local demo still occupies port 8080.

For a Hindsight demonstration, confirm the first scenario while the configured Cloud bank is available, then run the recurring incident with recall toggled on and off. Check the memory panel for the backend that supplied the records. A Cloud failure is visible and can use distinctly labeled local demo records. [Hindsight retain API](https://docs.hindsight.ai/api-reference/retain-memories/) [Hindsight recall API](https://docs.hindsight.ai/api-reference/recall-memories/)

## Run the checks

With the app running locally, use a second PowerShell window in the project directory. The HTTP suite creates synthetic incidents and saves a synthetic outcome. Point it to a local instance with demo-only memory for a clean run.

```powershell
$env:INCIDENT_TEST_URL = 'http://127.0.0.1:8080'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The Hindsight adapter tests replace network calls with fixtures. An authenticated end-to-end run requires your own Hindsight bank and credentials.

## Who it helps

A platform engineer responding to a checkout outage may need to compare a recent deployment, application metrics, and an identity audit event while preparing a handoff. The copilot gives the engineer and security analyst one record of what happened, what they checked, and who owns the remaining work.

The first buyer to validate is a platform or engineering lead with a rotating on-call team. A pilot would measure time to the first evidence-backed diagnostic check, repeat attempts at previously ineffective fixes, and how complete the incident handoff is.

## What the operator sees

| Capability | Operator experience |
| --- | --- |
| Incident timeline | See alerts, metrics, deploys, access changes, and approvals in timestamp order. Open the source behind each event. |
| Diagnostic brief | See the leading hypothesis, the evidence against it, and one read-only check that could resolve the uncertainty. |
| Security triage | Flag an access change with missing, expired, or mismatched approval. Show the account, affected service, and audit event for analyst review. |
| Containment and recovery | Revoke a confirmed synthetic compromised session under a built-in rule. Restore a known-good demo configuration through an explicit operator action. Record both results in the timeline. |
| Handoff | Draft a short brief with confirmed facts, open hypotheses, checks already tried, and remaining actions with owners. |
| Voice and text | Ask for the brief by push-to-talk or typing. Hear a concise answer and see the same findings with source links on screen. |

The JARVIS-style interaction is a quick way to navigate an active incident. Three demo commands cover its core use.

- **“What should I check first?”** Surface one diagnostic check and the evidence behind it.
- **“Challenge that diagnosis.”** Show conflicting evidence and a plausible alternative.
- **“Brief the next engineer.”** Summarize what happened, what was tried, and what remains open.

## How Hindsight contributes

**Retain.** When an engineer confirms an outcome, save a reviewed summary with the service, environment, time, checks performed, outcome, evidence links, and any approval scope or expiry. Include ineffective fixes and false alarms. Redact secrets and sensitive log fields before retention.

**Recall.** In a fresh session, retrieve relevant outcomes for the affected service and compare them with the current environment, deploy, and approvals. Show which prior result influenced the recommendation and whether it still applies.

**Make memory status visible.** The brief distinguishes current evidence, recalled history, and hypotheses. Empty recall and service errors appear as explicit states. The operator can disable recall for a side-by-side demo using identical current data.

## Defensive security and ethical control validation

The prototype uses synthetic audit events to exercise the team's detection and escalation workflow. Replay an approved access change as a benign control and a similar change outside its approval window as a case for review. Check whether the copilot cites the right records, distinguishes the two cases, and prepares a handoff for the right team.

An access event during an outage can merit a security review while the cause of the outage remains uncertain. The timeline keeps those conclusions separate. The local demo uses trusted fixture signals for automatic containment. Suspected cases go to a human reviewer. Voice and AI-generated briefs provide decision support. The demo never changes a live account or a production configuration.

## Components and prototype scope

| Component | Proposed role |
| --- | --- |
| Python application | Normalize synthetic alerts, deployment records, metrics, approvals, and audit events into one timeline. |
| Hindsight | Persist reviewed outcomes and recall them across sessions, scoped to the relevant service and environment. |
| OpenJarvis | Explain evidence, follow-up questions and diagnostic briefs locally. |
| Browser dashboard | Show the timeline, source links, recall state, suggested check, and handoff with voice and text controls. |
| Band AI desktop | Coordinate the event work and evidence in the team room. |

The hackathon prototype covers one checkout service, a small set of replay fixtures, three assistant commands, and a read-only incident view. The first evaluation uses synthetic data so the same scenario can be replayed consistently.

## Demo and acceptance criteria

1. Replay **Confirmed checkout session compromise**. Show the simulated session revocation and supporting audit record. Restore the known-good configuration and confirm the verified outcome.
2. Run **A similar checkout incident returns** twice with the same fixture, first with recall disabled and then enabled. Hindsight should surface the earlier lesson about checking session invalidation separately from service recovery. Compare the first suggested check and show that the containment rule stays consistent.
3. Replay **Approved checkout access change** and **Expired approval requires review**. Show the difference between routine activity and analyst review. Confirm that the latter does not revoke the session without trusted compromise evidence.
4. Ask for a handoff using voice or the equivalent on-screen control. Show the review state, the evidence, and the action history.

The demo passes when recall works after a fresh session, the UI links both current and historical evidence, an unavailable Hindsight service is visible, and the approved and expired-approval cases receive different dispositions. Text entry covers the same three commands if voice is unavailable.

## Starting code and current limits

The uploaded `incident-response-agent-main.zip` contains a Python CLI and a short setup README. The CLI seeds and diagnoses one built-in incident in the same run. It compiles, and a mocked successful recall passed retrieved text to Groq. Its Hindsight calls use routes that differ from the official Cloud API. In a mocked failure, the CLI inserted a hard-coded Redis incident and presented it as retrieved context. No authenticated end-to-end test was performed.

The original ZIP is an input to the design. The project in this directory has its own replay fixtures and acceptance checks. [Hindsight Cloud API reference](https://api.hindsight.vectorize.io/docs)

## Hackathon submission

The technical submission includes a documented GitHub repository, a recorded demo, a live demo, and an explanation of the Hindsight integration. The judging weights are innovation 30%, use of Hindsight memory 25%, technical implementation 20%, user experience 15%, and real-world impact 10%. [Problem statement](https://docs.google.com/document/d/1A4ezag02em823ZzYF34DiUVHUNLWI5ztm70QvWidWoQ)

The detailed content guide calls for one public English technical article and LinkedIn post per team member, plus one public team video on YouTube. Aim for 1,200–1,500 article words to satisfy both ranges in the guide. The video is 2–5 minutes at 1080p or higher. Keep the article and social post focused on the project and avoid using “hackathon” in their text, titles, or hashtags. [Content guide](https://docs.google.com/document/d/1Spy4cclvZtWFI_ynXLcSDGBSVqb_Zjp2M1ffXqWeOXU)

For the technical article, include an actual code snippet, an observed before-and-after example, and a limitation. Link the Hindsight GitHub repository, documentation, and Vectorize agent-memory page. Share the article on one of the listed subreddits. Put the project GitHub link in the social post, and add the article and Hindsight GitHub links in comments. Tag Code.in where requested. [Content guide](https://docs.google.com/document/d/1Spy4cclvZtWFI_ynXLcSDGBSVqb_Zjp2M1ffXqWeOXU)

