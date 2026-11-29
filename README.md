# Muraiyedu (முறையீடு) – voice-first civic complaint prototype

Run: `docker compose up --build`, then open http://localhost:8000 in Chrome (officer page at /admin).

## Run
    pip install -r requirements.txt
    uvicorn main:app --reload
    # citizen:  http://localhost:8000/        officer: http://localhost:8000/admin

Speech recognition/synthesis need **Chrome (Android or desktop)** and **HTTPS or localhost**.
To try it on a phone, tunnel with e.g. `ngrok http 8000`. Tamil TTS needs a Tamil voice
installed on the device (Android: Google Speech Services → Tamil).
The SQLite file `muraiyedu.db` is created on first start with 20 rows labelled SIMULATED DATA
(delete the file to reseed).

## Where the spec rules live
- Flow, noise retries, silence handling, confirm loop, big-button fallback: `static/index.html`
- Keyword dictionary (Tamil / English / Tanglish), masking, grouping, spike rule, seed: `core.py`
- API: `main.py`

## Decisions to review
- Spike rule: >=5 in 24 h, OR >=3x the previous 7-day daily average **with at least 2 complaints**
  (otherwise a single report in a quiet ward would always be red).
- "location unclear" is flagged only when both ward and landmark are missing; a landmark-only
  complaint is kept but cannot auto-group (grouping needs a ward).
- Chrome often reports confidence 0 for Tamil; 0 is treated as "unknown" and skips the 0.6 check.
- /admin has no login (spec leaves it out); put it behind a network rule before any real use.
- Names/phones are masked by pattern ("my name is X", "என் பெயர் X", 10-digit numbers) – not perfect.
- Test the keyword lists with real Madurai/Coimbatore/Chennai/Tirunelveli speakers before pilots.
