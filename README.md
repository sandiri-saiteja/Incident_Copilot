# Incident Copilot

Incident Copilot is a local dashboard for investigating application failures and security alerts. It brings live events, deployment changes and recovery history into one timeline. You can ask questions by voice or text, compare an incident with earlier cases and see which recovery steps have been verified.

For example, a checkout service can start responding again while a compromised session remains active. Incident Copilot tracks service recovery and session revocation separately so you can check both before closing an incident.

[Read the illustrated project walkthrough](Incident-Copilot-Illustrated.pdf)

## What it does

| Component | Behavior |
| --- | --- |
| Live monitor | Streams alerts from connected applications and shows the source, time, reported cause and supporting evidence. |
| Incident assistant | Uses OpenJarvis and Ollama for local explanations, follow-up questions and handoff summaries. Evidence mode works without a language model. |
| Incident memory | Searches Hindsight or local storage for earlier cases with the same service, environment and failure pattern. |
| Guardian Android | Receives sanitized sync and runtime diagnostics through a USB bridge. Shows previous observations and suggested checks without repeating database writes. |
| Notes recovery | Restarts an exited worker, corrects an invalid page size and revokes sessions flagged as compromised by a trusted source. |
| Shield | Tracks rejected intake requests, including authentication failures and malformed reports. |

## Run locally

Use Python 3.10 or later. From the project root in Windows PowerShell, run the following commands.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe app.py
```

Open [Incident Copilot](http://127.0.0.1:8080) and select the orb to enter the dashboard. The local incident replay and rules-based explanations work without API keys.

### Explore an incident

1. Select **Confirmed checkout session compromise** and run the replay.
2. Review the deployment, rise in checkout errors and session revocation on the timeline.
3. Ask **What should I check?** or select **Handoff** for a summary.
4. Restore the simulated configuration and confirm the outcome.
5. Run **A similar checkout incident returns** with **Use memory** off and then on. Compare the brief and the session state.

The checkout scenarios use synthetic events. The replay changes only the simulated incident. The Notes supervisor operates on a separate local service.

## How recovery works

The recovery supervisor checks the current application state, looks up similar failures and selects a predefined repair. When a recalled record matches a verified local receipt, the supervisor can skip the earlier diagnosis. It still checks whether the repair applies to the current target.

The supervisor saves progress before applying a repair. After an interruption, it checks whether the action already succeeded before trying again. It records a successful outcome only after verification. Three unsuccessful attempts move the case to manual review.

The language model explains the evidence. It cannot execute commands, change recovery policy or authorize a repair.

### Try automatic recovery

Set `NOTES_RECOVERY=1` in `.env` and restart Incident Copilot. The managed Notes API listens on port 8091 by default. Run one supervisor per data directory.

In a second PowerShell terminal, deliberately set an invalid page size in the local Notes service.

```powershell
.\.venv\Scripts\python.exe -m backend.notes bad-setting
Invoke-RestMethod http://127.0.0.1:8080/api/recovery/status
```

Watch **Notes recovery** in the dashboard. After verification, repeat the command to see whether a previous repair was reused. This example uses the default data directory.

## Configuration

Keep credentials in the local `.env` file or backend environment variables. Restart the application after changing settings. See [.env.example](.env.example) for the available options.

| Setting | Purpose |
| --- | --- |
| `PORT` | Dashboard port, default 8080. |
| `OPENJARVIS_MODE` | Use `private` for the installed local runtime, `external` for a dedicated loopback server or `off` for evidence-only operation. |
| `OPENJARVIS_MODEL` | Local Ollama model, default `qwen3.5:2b`. |
| `OPENJARVIS_PYTHON` | Path to the Python interpreter in the existing OpenJarvis installation. |
| `OPENJARVIS_PRIVATE_PORT` | Private OpenJarvis port, default 8011. |
| `OPENJARVIS_PORT`, `OPENJARVIS_API_KEY` | Port and backend bearer key for external mode. |
| `HINDSIGHT_API_KEY`, `HINDSIGHT_BANK_ID`, `HINDSIGHT_BASE_URL` | Optional cloud memory credentials, bank and API endpoint. |
| `JARVIS_INGEST_TOKEN` | Shared bearer token for authenticated application reports and the Guardian bridge. Intake stays disabled until configured. |
| `NOTES_RECOVERY`, `NOTES_PORT` | Enable the supervised Notes service and choose its port. Recovery is off by default. |
| `INCIDENT_DATA_DIR` | Directory for local records, diagnostic queues and recovery checkpoints. Defaults to `data/`. |

For local AI, start Ollama with the selected model installed. Private mode starts a dedicated OpenJarvis process with a temporary bearer key and no autonomous tools. If the model is unavailable, the dashboard retains rules-based incident guidance. The app never switches to a paid AI provider automatically.

## Connect an application

A trusted backend can send a JSON report to `POST /api/live/report`. Set the same intake token on the server and sender. This PowerShell example assumes the sender has the token in its process environment.

```powershell
$headers = @{ Authorization = "Bearer $env:JARVIS_INGEST_TOKEN" }
$report = @{
    kind = "error"
    service = "Orders"
    title = "Order lookup timed out"
    location = "GET /orders"
    code = 504
    cause = "The upstream request exceeded its deadline."
} | ConvertTo-Json

Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/api/live/report -Headers $headers -ContentType application/json -Body $report
```

A report creates an alert. To enable repairs for another application, implement an adapter with a live precondition, diagnosis, idempotent repair and independent verification. See [the Notes adapter](backend/notes.py) and [recovery engine](backend/recovery.py).

### Guardian Android integration

The Guardian Flutter application lives in a separate workspace. This repository includes the Python bridge. Connect an authorized Android device over USB, open **Guardian Sync Diagnostics** and ensure Android Debug Bridge (`adb`) is on your PATH.

```powershell
.\.venv\Scripts\python.exe guardian_bridge.py --source sync --port 8080
```

Select **Check incident sync setup** on the phone. The Guardian panel displays the latest diagnostic, its memory status and any matching earlier observation. Restart the bridge when the Android process restarts.

The relay accepts only the event type, operation, reason and timestamp. It excludes incident contents, coordinates, account identifiers and raw exceptions. A reported error is stored separately from a verified recovery. Events that occur while the bridge is disconnected may be missed.

## Development and testing

The backend uses Python, Flask and SQLite. The browser interface uses HTML, CSS and JavaScript. The dashboard streams live alerts through server-sent events.

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q
node tests/orb-intent.test.js
```

The JavaScript test requires Node.js. To include the HTTP replay tests, set `INCIDENT_TEST_URL` to an isolated running instance before starting pytest. Those tests create incidents and save outcomes.

Keep the Flask development server on loopback. Before enabling cloud memory, review which incident information your organization permits you to store externally.
