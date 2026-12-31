# Folio newspaper desk

First local prototype from [PLAN.md](PLAN.md). Use trusted development data only. This is a single-operator application with no login. Keep both servers on loopback.

## Run the sample on Windows

From the repository root in PowerShell, use the existing environment at `backend/venv`. On a fresh checkout, first run `python -m venv backend/venv` with Python 3.13.

```powershell
Set-Location backend
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

In a second terminal from the repository root, use Node 22 and npm.

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev -- --hostname 127.0.0.1
```

Open [Folio](http://127.0.0.1:3000) and choose **Open sample issue** or **Review clippings** on The Valley Post. The backend renders the two-page PDF and runs local OCR on each page. The sample reuses three columns on both pages. Local data is under `backend/data`.

## Review automatic clippings

1. Select a pending card. The card uses a Pillow crop from the stored page. The editor highlights the proposal in context. OCR percentages refer to recognized lines, not category or boundary accuracy.
2. Correct the headline, category and text. Change the crop percentages or remove a region and redraw it. Reorder regions using **Move up**. Edits to geometry do not regenerate the text.
3. Use **Join another story** to append a continuation from this PDF, then save. **Split ½** immediately saves a horizontal split as two pending items. Adjust the bounds and redistribute the text manually. **Add missed story** creates a manual candidate.
4. Select **Approve** or **Reject**. Choose a news category before approving. Decisions are final in this prototype. Only approved records appear at `GET /approved/{source_id}`. Review history and initial predictions are kept separately from editable content.

RapidOCR runs bundled PP-OCRv3 models through ONNX Runtime. OpenCV identifies large illustration areas. Headline size, horizontal overlap and line spacing guide grouping. Category suggestions use English keyword rules. Small headlines, mixed scripts, complex column flows, photos and ads can cause missed or incorrect clips. Compare against every page before finishing review.

The sample is generated internally. External uploads remain blocked without the queue and scanner. Local and Compose databases and file stores are separate. To upload real test files, start the Compose backend first.

## Run the development processing stack

Stop the standalone API. With Docker Compose installed, run these PowerShell commands from the repository root. The first command creates a local ignored credentials file only if missing.

```powershell
if (!(Test-Path .env)) {
    "POSTGRES_PASSWORD=$([guid]::NewGuid().ToString('N'))", "RABBIT_PASSWORD=$([guid]::NewGuid().ToString('N'))" | Set-Content .env -Encoding ascii
}
docker compose up --build
```

Keep the same frontend running. Wait for ClamAV signatures to load before submitting test PDFs. The API streams PDFs to private disk, then Celery receives a source ID through RabbitMQ. Scanning, parsing and rendering run in one worker task. If the scanner fails, the source stays blocked. Use Retry after service recovery. Successful rendering automatically schedules one task per page on `ocr.extract`. Confirm the edition and date before opening the candidates. Failed pages can be retried without replacing completed reviews.

## Checks

- Backend from `backend` — `.\venv\Scripts\python.exe -m pytest -q`. Tests use a temporary SQLite database and simulated scanner and queue responses.
- Frontend from `frontend` — `npm.cmd run build` and `npm.cmd test` (type check).
- API docs — [local Swagger UI](http://127.0.0.1:8000/docs).

## Scope and next steps

The global 20-slot quota represents one local user. Each PDF is capped at 10,000,000 bytes. A provisional 100-page limit bounds rendering. Publication names for multiple uploads come from filenames. Confirmation is manual. Rendered files awaiting confirmation remain private to this development instance.

Before shared use, implement identity and per-workspace authorization, isolated validation with restricted network and storage access, scanner freshness checks, quotas and rate limits, stale job recovery and cleanup, migrations and immutable object storage. Validate the live Compose stack and failure paths. The current scanner and PDF checks do not guarantee safety. No public deployment.

Subsequent milestones include labelled layout evaluation, automated masthead checks, category trees, secondary tags, role separation, exports, search and event grouping.
