# ATS web app (HML resume screening)

Flow: HR logs in -> pastes/uploads a job description -> sets skills and shortlist size -> uploads resumes ->
Screen -> ranked cards with score, reasons and evidence -> Copilot chat -> Export PDF (then everything is deleted).

## Run locally (offline demo, no Gemini key)
    pip install -r requirements.txt
    python -m app.auth "choose-a-password"          # prints a hash
    set ATS_USERS=hr=<hash>                          # (Windows)   export ATS_USERS=hr=<hash>   (Mac/Linux)
    uvicorn app.main:app --port 8000                 # open http://localhost:8000
There is no login page. The app opens straight to the screening page and each browser gets its own private workspace.
To add a sign-in again, set ATS_USERS (see below).

## Copilot
The Copilot is docked beside the results (a slide-over drawer on small screens). Press `/` anywhere to jump to it.
Common questions are answered instantly from the scores, with no Gemini call: the shortlist, why a candidate is
ranked where they are, compare the top 3 or two ids, who is missing a must-have, who has a skill, ties at the cutoff
and a summary. Everything else goes to Gemini. Each answer is labelled "Instant answer" or "AI answer".

## Environment variables
| Name | Meaning |
|---|---|
| ATS_USERS | optional. `user=hash;user2=hash`. Leave it out for no login page |
| ATS_SESSION_SECRET | long random text; signs login cookies |
| GEMINI_API_KEY | turns on Gemini (otherwise offline rule-based demo mode, shown in the header) |
| GEMINI_MODEL | default gemini-3.7-flash |
| ATS_RPM, ATS_BATCH_SIZE, ATS_WORKERS, ATS_MAX_FILES, ATS_MAX_FILE_MB, ATS_IDLE_MINUTES | optional limits |

## Tests
    python -m pytest -q        # 54 tests, offline

## Render (do this last)
Root directory `ats-web`; build `pip install -r requirements.txt`; start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`;
health check path `/healthz`; add the environment variables above as secrets.

## Not tested yet
GeminiExtractor and GeminiChat (need google-genai, a key, network), real uvicorn serving, a browser run of the page, Render.


## Contact and resume buttons
Each candidate row has three buttons: view the original resume (PDFs and text open in a new tab, Word files download),
email the candidate, and ask the Copilot. The email address is read from the resume by code and stays on the HR screen:
it is removed from the text sent to Gemini. The email button opens a dialog with the date and time of the interview;
"Open in email app" or "Open in Gmail" then starts a ready-made invitation. Nothing is sent by the server.
