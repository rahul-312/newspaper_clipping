# Newspaper clipping platform

The backend retains the original PDF as the source of truth and stores an image for every page. Scanned newspapers enter as PDFs. The default workflow is automatic clipping followed by mandatory human review. Manual drawing covers corrections and missed articles.

## Release scope and terminology

The first release covers upload, page rendering, OCR, automated story assembly, classification, review, event grouping, search and export. Automated client matching and delivery follow the internal pilot.

| Concept | Meaning |
|---|---|
| Issue | A dated edition, including a supplement identifier when applicable |
| Source | One immutable PDF version of an issue |
| Story | One article anchored to one source throughout its lifetime |
| Revision | A saved version of the story's content, ordered regions and classification |
| Clipping | The reader-facing presentation of an approved revision, downloadable as PDF or image |
| Event | A collection of independent stories about the same incident across dates and publications |
| Category | A reusable subject classification, such as Accident or Agriculture |

```mermaid
erDiagram
    ISSUE ||--o{ SOURCE : versions
    SOURCE ||--o{ PAGE : renders
    SOURCE ||--o{ STORY : contains
    STORY ||--|{ REVISION : tracks
    REVISION ||--o{ REGION : orders
    PAGE ||--o{ REGION : supplies
    REVISION }o--o{ CATEGORY : classified
    REVISION }o--o{ LOCATION : concerns
    REVISION }o--o{ TAG : mentions
    STORY }o--o{ EVENT : covers
    REVISION ||--o{ EXPORT : produces
```

## Batch uploads and document safety

**Limits.** An authorized operator can submit 1–20 newspaper PDFs per batch. Each PDF must contain 1–10,000,000 bytes (10 MB), for at most 200 MB of file data per batch. Enforce at most 20 active file reservations per user across tabs and concurrent batches. Release slots after validation, cancellation or expiry. Rate-limit new reservations and retries per user and workspace.

1. **Select and reserve.** Show the file count, per-file size and publication, edition, date and supplement for each row. Flag invalid rows before transfer. Reject a manifest with more than 20 entries before allocating storage. Allocate one server-generated slot per file in a transaction that locks the user's quota. Bind each slot to its owner, workspace and issue.
2. **Stream into quarantine.** Send each file separately through the API. Enforce the limit at the proxy and count actual bytes while streaming, even when the declared size is missing or incorrect. Abort on byte 10,000,001 with HTTP 413 and discard partial data. Use private, non-executable storage, opaque filenames and single-use writes. Never expose quarantine links or feed pending files to normal rendering, OCR or indexing.
3. **Check the bytes.** Allow only normalized .pdf filenames, check the detected file type and PDF signature, and treat the browser MIME type as a hint. Scan the exact immutable object version with a private antivirus service such as ClamAV. Block detections. Hold files for retry if scanning times out, skips data, exceeds limits, has stale signatures or is unavailable. Require a complete clean result.
4. **Validate structure.** In an isolated worker, parse the full document. Reject malformed, encrypted, empty or unsupported PDFs and documents containing scripts, launch actions, embedded files or interactive forms. Disable external resource access. Run the scanner, parser and renderer with least privilege, isolated temporary storage and bounded CPU, memory, runtime, page count, expanded bytes and rendered pixels. Keep engines and signatures updated.
5. **Check the newspaper.** After technical checks, generate a raster preview in isolation. Compare the first page's masthead, date and edition with the intended issue using extracted text or OCR where available. Show operators the preview for confirmation. Route mismatches and uncertain results to a reviewer who can inspect additional raster pages, correct the issue assignment or reject the file. Human review cannot override security failures.
6. **Accept independently.** Promote only the verified object version after rechecking its checksum and issue assignment. Never allow an accepted slot to be overwritten. Show progress and a clear reason per rejected file. Continue processing successful files in a mixed batch. Audit scan verdicts, engine versions and review decisions. Expire abandoned and rejected objects under a short retention policy.

The viewer serves generated images. Keep original PDFs backend-only and build downloads from approved raster crops. Escape filenames and extracted text in the UI. These controls reduce risk and cannot guarantee detection of every threat. See the [OWASP File Upload Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).

## PDF ownership and page integrity

Each issue identifies a publication, edition, date and supplement. Each accepted PDF belongs to exactly one issue and has a permanent source ID. Every story and its clipping belong to exactly one source ID, even when it spans multiple pages.

1. Upload into a temporary private location. The backend validates the PDF, records its SHA-256 checksum and page count, and saves the verified bytes under an immutable key such as `{workspace_id}/{source_id}/original.pdf`. Only the backend may write permanent files.
2. Create one page record per PDF position from 1 through N. A worker loads the exact stored PDF version by source ID and renders position i using PDF index i minus one. Printed page labels are for display only.
3. Persist each full-resolution image and thumbnail under the same source prefix, for example `pages/0003/master.png` and `pages/0003/thumb.webp`. Record dimensions, rotation, rendering settings and checksums. Retain these images alongside the PDF. Only workers can register derived files.
4. Mark the source ready after verifying all N positions have stored images. Retry missing or corrupt images from that same PDF and verify the result against the recorded checksum. Flag discrepancies for review. OCR readiness is independent.
5. A corrected PDF gets a new source ID. Switch the issue's active source only after the replacement is ready. Keep old PDFs, images and clipping references intact. Never switch an open editor, queued job or export to a different version automatically.

The editor displays publication, edition, date, PDF version and page position. Opening another PDF starts a separate selection. Each submitted region carries the source ID, page position and coordinates. Reject the entire request if any source ID differs from the route or saved story, even if the same page number exists in both PDFs. The API resolves file keys itself. Source attribution comes from the linked issue.

## Product goal

Turn a newspaper page into a searchable, attributable clipping. A reader should be able to open the exact source page, see the selected regions in context, and download an approved copy.

## End-to-end workflow

1. An operator chooses publication, edition, issue date and language. The app checks for an existing issue and lets the operator resume it or add a distinct supplement.
2. The browser sends up to 20 PDFs through the upload API. Each file passes the quarantine and newspaper checks above before source creation. The issue screen shows progress and failed pages.
3. After security validation and rendering, a worker automatically processes each page. Check issue identity before releasing candidates for approval. No operator drawing is needed to start extraction.
4. Detect text lines and headline candidates, group nearby columns, extract article text, suggest categories and generate ordered crop previews. Record page status, extraction version, OCR confidence and the original prediction. Never auto-publish.
5. The review desk shows candidates next to the source. Reviewers can adjust regions, correct headline, text and category, join continuations, split stories, add missed articles and reject ads. Keep corrections and decisions separate from predictions.
6. A reviewer checks the clipping against the source, returns it with a reason or approves that revision. The library indexes the approved text. A later edit creates a new draft.
7. A reader searches by keyword, publication, date, edition, language, category, location, event or tag. The reader opens a result in context and exports a PDF or image with publication, edition, date and page numbers where permitted.

## Story builder and classification

**Worked example.** A newspaper reports a tractor accident involving farmers. The operator opens PDF A and selects the following rectangles. The preview assembles them in the chosen order, which can differ from page order.

| Order | PDF position | Region type | Treatment |
|---|---|---|---|
| 1 | 1 | Headline | Suggest the title from selected words |
| 2 | 1 | Body | First column |
| 3 | 1 | Body | Second column |
| 4 | 7 | Continuation | Append the rest of the article |
| 5 | 7 | Photograph | Preserve the crop and omit it from body OCR |
| 6 | 7 | Caption | Keep with the photograph |

Also support subheadlines and bylines. Show the live crop sequence next to editable text. Assign OCR words by center point, deduplicate overlapping word IDs within a page and flag ambiguous selections. Let operators resize, reorder or remove regions without changing the master. Corrected text remains separate from page OCR and original image pixels.

**Classification rules**

- A draft may be incomplete. Submission requires a headline, at least one valid region and exactly one active primary category. The operator can assign multiple distinct secondary categories. Choose the most specific applicable node. For this story, select Road Accident under Accident as primary and Agriculture as secondary. Store the selected nodes and derive their ancestors.
- Add Tractor and Farmers as tags. Add the reported location if known. Locations form a separate hierarchy such as India → Karnataka → Mysuru district. Never infer the incident location from the newspaper edition alone.
- Admins can add, rename and deactivate categories. Reject parent cycles and duplicate sibling names. Deactivation hides a branch from new selections while preserving existing records and historical filters. Audit changes. Keep parentage stable for categories already used.
- Seed Accident with Road Accident, Railway Accident, Industrial Accident and Fire Accident. Seed Agriculture with Crop Production, Farmer Issues, Irrigation and Crop Damage. Other editable starting categories include Crime, Politics, Education, Health, Environment, Business, Sports and Infrastructure.
- A reviewer can link a second newspaper's report to the same event after checking the incident, date and location. Display linked stories by publication date with their own attribution. Linking or unlinking never changes regions or source IDs. Only show stories a reader can access.

**Search and reports.** Combine filters across dimensions, match any selected value within a dimension and include descendants for parent categories and locations. Offer a primary-only toggle. Count distinct story IDs in each group. In the example, both Accident and Agriculture find the story, and the combined result counts it once. Display a separate distinct event count for incident analysis. Use issue date for publication reports and event date for incident reports.

**Output.** Build a clipping from full-resolution crops in reading order, preserving aspect ratios and adding source attribution. Paginate long PDFs at region boundaries where possible. Provide searchable corrected text in the reader. A category report can combine approved clippings from several PDFs, with separate attribution and page breaks per story. Freeze the revision list at request time and recheck permissions before download.

## Architecture

```mermaid
flowchart LR
    UI[Web app] --> API[Application API]
    UI -->|Authorized downloads| S[(Private object storage)]
    API -->|Limited streams| T[(Quarantine)]
    Q --> V[Isolated scan and validation]
    V -->|Read pinned upload| T
    V -->|Verdict and preview| API
    API --> DB[(PostgreSQL)]
    API --> S
    DB -->|Transactional outbox| R[Event relay]
    R --> Q[RabbitMQ]
    Q --> P[Page processing]
    Q --> E[Export worker]
    P <--> S
    E <--> S
    P -->|Page results| DB
    E -->|Export status| DB
    API -->|Authorized search| DB
```

Use one repository and independent processes for the API, processing and exports. Keep business rules in the API. Isolate CPU-heavy work so a large issue cannot block editing. Begin with one database and explicit ownership per schema. Split deployments further when workload or team ownership justifies it.

| Component | Suggested implementation | Responsibility |
|---|---|---|
| Web | Next.js, TypeScript, React Konva | Uploads, page viewer, selection, review, library and administration |
| Application API | Python, FastAPI, SQLAlchemy, Alembic | Identity integration, permissions, issue catalog, story revisions, taxonomy, events, review, search and job requests |
| Upload validation | Private ClamAV and isolated PDF inspection workers | Scan quarantined files, inspect structure and prepare issue verification previews |
| Page processing | Python, PDFium, RapidOCR (ONNX), OpenCV and Pillow | Render pages, recognize lines, group articles, classify and crop for review |
| Export | Python, Pillow, ReportLab | Crop full-resolution pages, assemble ordered regions, add attribution and generate private files |
| Messaging | RabbitMQ and Celery | Separate validation, rendering, OCR and export queues, retries and failed job handling |
| Persistence | PostgreSQL and S3-compatible storage | Metadata, search and job state in SQL. Originals and derived files in object storage |

## Frontend

| Route | Main interaction | Important states |
|---|---|---|
| /issues | Filter by publication and date, add an issue, resume processing | Duplicate issue, interrupted upload, partial success |
| /issues/:id | Browse thumbnails and retry failed pages | Processing, ready, failed, OCR unavailable |
| /sources/:id/stories/:storyId | Thumbnail rail, zoomable canvas, ordered region list, classification and text editor | Autosaving, saved, conflicting edit, unsaved changes |
| /review | Compare a revision with the source and return or approve it | Empty queue, outdated revision, rejection reason |
| /library | Search, filter, preview, open source and download | No matches, pending export, restricted download |
| /events | Group reports and browse incident timelines | Unlinked story, restricted access, unknown incident date |
| /reports | Filter by date, category and district, inspect counts and compile PDFs | No results, queued, ready, failed |
| /settings/categories | Manage the category tree and preview affected stories | Name collision, archived branch |
| /settings | Manage members, publications and permissions | Role changes and access restrictions |

Use desktop-first editing with keyboard shortcuts, undo, redo and accessible controls for moving and resizing selections. Support mobile browsing. Load only visible pages at the required resolution. Poll job status initially.

**Coordinate contract.** Each page has an immutable upright master image, width, height and rotation applied. Save rectangles as normalized x, y, width and height relative to that master. Invert viewport zoom and pan before saving. Use the same geometry for OCR, preview and export. Replacing a source creates a new version so existing clippings keep their original alignment.

## Database design

Use UUID keys, workspace scope and UTC timestamps. Keep issue dates as local calendar dates. The following lists the important fields, omitting routine keys.

| Tables | Fields and relationships |
|---|---|
| workspaces, users, memberships | User identity provider subject, workspace, role. Unique membership per user and workspace |
| publications, editions | Publication name, edition name, locale, default OCR languages |
| issues | Edition, issue date, supplement, active source ID, status. Unique by workspace, edition, date and supplement |
| upload_batches, upload_items | Owner, workspace, issue per item, batch slot 1–20 unique within batch, expiry, quarantine object version, byte count, checksum, state, rejection reason and optional accepted source ID |
| upload_checks | Item, object version, checksum, check type, engine version, result, time and reviewer when applicable |
| sources | Issue, PDF version, immutable object key and version, SHA-256, byte count constrained to 1–10,000,000, page count, status. Unique issue and version |
| pages | Source ID, page position, printed label, dimensions, rotation, render settings, master and thumbnail keys and checksums, state. Unique source and position |
| page_text | Source ID, page position, extraction version, method, language, plain text, word geometry file key, confidence |
| stories | Source ID, creator, active draft ID, published revision ID, archived timestamp |
| revisions | Source ID, story ID, revision number, headline, byline, extracted text, corrected text, language, workflow state, lock version |
| regions | Source ID, revision ID, page position, region type, optional extraction version, reading order, x, y, width, height. Unique order per revision |
| categories, revision_categories | Category ID, parent ID, name, active flag. Join by revision and category with is_primary |
| locations, revision_locations | Location ID, parent ID, type, name. Unique revision and location pair |
| events, event_stories | Title, incident date if known, summary, location. Unique event and story pair, linked by and linked at |
| tags, revision_tags | Workspace tag names and revision associations |
| reviews, audit_events | Actor, revision, decision, reason, event type and time |
| jobs, outbox | Task type, input key, attempt, status, error, heartbeat, event payload and delivery time |
| exports, export_items | Format, output key, requester, status, expiry. Ordered items pin approved revision IDs, one for a single clipping |

- Enforce the following composite foreign keys with matching unique keys on the referenced tables. Include workspace ID in each key and apply row-level security. Require all source references except the pending issue's active pointer. Prevent reassignment of accepted sources and their descendants. Restrict deletion of referenced records.
  - Issue (id, active_source_id) references source (issue_id, id).
  - Revision (source_id, story_id) references story (source_id, id). Draft and published pointers must reference revisions of that same story.
  - Region (source_id, revision_id) references revision (source_id, id). Region (source_id, page_position) references page (source_id, page_position). Sharing source_id across both keys prevents cross-PDF selections.
  - Page text references the same page key. When supplied, a region's extraction version must belong to that exact page.
- Add a unique index on revision_categories (revision_id) where is_primary, scoped by workspace. Enforce at least one primary at submission using a transactional state transition. Lock the revision while validating its regions and assignments. Freeze child rows with the submitted revision. Copy them into the next draft for edits.
- Index classification joins in both directions. Resolve descendant IDs with recursive queries. Keep event links on stories, so a text correction preserves the incident grouping.
- Check region bounds and positive area. Index issue dates, review queues and job status.
- Start with PostgreSQL full-text search and a GIN index over weighted headline and body. Add trigram matching for OCR spelling errors. Evaluate actual target languages on sample issues before choosing tokenizers or a separate search engine.
- Approval atomically updates the published revision pointer and audit history. Search and exports resolve this pointer. Keep submitted revisions immutable. Returning one opens a new editable copy.

## Workflow and permissions

| Role | Actions |
|---|---|
| Operator | Upload, process, assemble, classify and submit drafts |
| Reviewer | Compare with original pages, approve or return with a reason, manage event links |
| Reader | Search published stories and view permitted reports. Download and full-page access require separate grants |
| Administrator | Manage workspace membership, publications, taxonomy, retention and access policies |

- Source processing moves from uploaded to validated, rendering and ready. Invalid files are rejected. Failed pages can be retried. Duplicate uploads of identical bytes for the same issue resolve to the existing source. Confirm version creation when bytes differ.
- Draft → submitted → approved or returned. Returning creates a fresh draft from the frozen submission. Approving publishes exactly the reviewed revision. Archiving a story removes it from active search and reports while retaining its history.
- Keep at most one open draft or pending submission per story. Record actor, time and decision on every transition. Readers see only the published revision. Flag superseded PDF versions and default current coverage reports to active sources, with an explicit historical filter.

## API contracts

Expose versioned JSON endpoints under /api/v1. Generate the frontend client from OpenAPI. Scope every request using authenticated membership.

| Method and route | Result |
|---|---|
| POST /issues | Create an issue or identify an existing one |
| POST /upload-batches | Reserve 1–20 issue-bound slots. Return 422 for invalid manifests and 429 for exhausted user quota |
| PUT /uploads/{id}/content | Stream one raw PDF into its reserved slot. Return 202 for pending validation, 413 for excess bytes or 415 for unsupported type |
| GET /upload-batches/{id} | Return per-file progress, rejection reasons and permitted preview or source references |
| POST /uploads/{id}/decision | Confirm, correct or reject issue assignment subject to role and scan state |
| GET /issues/{id} | Return issue metadata and active source ID |
| GET /sources/{id}/pages | Return ordered page states and authorized preview links for this PDF version |
| GET /jobs/{id}, POST /jobs/{id}/retry | Inspect a job or retry a failed operation |
| POST /sources/{id}/stories | Create a draft with ordered regions scoped to this PDF version |
| PATCH /revisions/{id} | Autosave with If-Match, return 412 for a stale edit |
| POST /revisions/{id}/submit, POST /revisions/{id}/reviews | Submit, approve or request changes |
| GET /stories/{id}, GET /review | Load an authorized working copy or the review queue |
| GET /categories, POST /categories, PATCH /categories/{id} | Browse or maintain the category tree |
| GET /locations, GET /tags | Look up classification values |
| POST /events, GET /events/{id} | Create an incident or read its permitted timeline |
| PUT or DELETE /events/{id}/stories/{storyId} | Link or unlink coverage |
| GET /clippings?q=... | Search published stories by text, category, location, publication, date, language, event and tags with cursor pagination |
| GET /reports/summary, POST /reports/exports | Count matching stories and queue an attributed collection |
| GET /clippings/{storyId} | Read clipping, attribution, source references and allowed actions |
| POST /clippings/{storyId}/exports, GET /exports/{id} | Queue a format and retrieve an expiring link when ready |

**Example draft request** for `POST /api/v1/sources/pdf-a/stories` using short illustrative IDs and normalized coordinates.

```json
{
  "headline": "Tractor accident injures five farmers",
  "primary_category_id": "road-accident",
  "secondary_category_ids": ["agriculture"],
  "tags": ["Tractor", "Farmers"],
  "location_ids": ["mysuru-district"],
  "regions": [
    {"source_id":"pdf-a","page_position":1,"type":"headline","order":1,"x":0.1,"y":0.1,"width":0.6,"height":0.05},
    {"source_id":"pdf-a","page_position":1,"type":"body","order":2,"x":0.1,"y":0.16,"width":0.28,"height":0.5}
  ]
}
```

The response includes story ID, draft revision ID and ETag. Save later regions and classification together in one PATCH. Reject mixed sources or invalid coordinates with 422, conflicting workflow transitions with 409 and stale saves with 412. Support idempotency keys for draft creation, batch reservations and exports.

## RabbitMQ and Celery

RabbitMQ is the selected broker for Celery. PostgreSQL holds durable job status and retry history for the API. The initial release requires no separate Celery result backend. Queue messages carry job IDs and version references only. Workers resolve authorized storage locations from the job record.

| Durable queue | Worker input and eligibility |
|---|---|
| security.validate | Quarantined upload ID and immutable object version |
| pdf.render | Accepted source ID and page position, only after all upload checks pass |
| ocr.extract | Verified page image and extraction version |
| clipping.export | Export ID with an ordered list of approved revisions stored in PostgreSQL |

- Commit each job and outbox entry together. Publish persistent messages with publisher confirms and mandatory routing. Mark the entry delivered only after confirmation with no routing failure. Retry unconfirmed deliveries.
- Use late acknowledgements for idempotent tasks. Commit results before successful return. Deduplicate by job ID and enforce unique output keys per input version. Reconcile stale jobs using PostgreSQL heartbeats so a lost worker cannot strand work.
- Retry transient failures with bounded exponential backoff and jitter. Record exhausted attempts in PostgreSQL for operator review. Route rejected messages without requeue to a dead-letter queue and alert on backlog. A malware verdict blocks the upload. A scan outage keeps it quarantined. OCR failure still allows manual transcription. Never overwrite user corrections on retry.
- Test broker restart, duplicate delivery, unroutable messages and worker loss between result commit and acknowledgement. Verify recovery produces one logical result and never bypasses validation.

## Deployment and operations

- Run the web app, API, workers, PostgreSQL, RabbitMQ and local S3-compatible storage with Docker Compose. Use separate development, staging and production environments.
- In production, use managed PostgreSQL, private storage and RabbitMQ. Scale Celery workers independently by queue age and memory use. Keep secrets outside source control.
- Use an OIDC identity provider. Grant operators draft access, reviewers approval rights, readers approved access and admins configuration rights. Restrict source access and downloads separately according to publication permissions.
- Validate actual file types, sizes, page counts and pixel limits. Isolate document parsers with CPU, memory and time limits. Block public bucket access and expire abandoned uploads and generated exports.
- Track queue age, page failures, OCR quality, search latency, export time and processing cost per page. Correlate logs by issue and job ID. Avoid logging article bodies or signed URLs.
- Back up PostgreSQL, version source objects, rehearse restores and define retention by publication. Run migrations in staging before release.

**Release checks.** Run lint, type checks, unit tests, migrations on a disposable database and browser tests in CI. Deploy versioned containers to staging, smoke-test the upload-to-export workflow, then promote the same images. Maintain backward-compatible migrations through rollback. Alert on stalled rendering, failed exports and missing objects.

**Capacity planning.** Before the pilot, measure representative digital and scanned PDFs in the target languages. Record pages per day, peak batch size, page render and OCR times, image sizes and concurrent editors. Estimate daily storage as PDF bytes plus page count multiplied by average master, thumbnail and OCR bytes per page, plus exports. Include retained versions and backups. Choose worker counts from measured processing time and the team's required turnaround.

## Delivery plan

| Milestone | Build | Exit test |
|---|---|---|
| 1. Working clipping prototype | Repository, local stack, migrations, test workspace, upload, single-page PDF rendering, rectangle selection, persisted draft and internal crop preview | Upload a real sample, refresh, reopen the crop and compare exported pixels against the source |
| 2. Issue processing | Batch quotas, quarantine, malware scanning, issue verification, multi-page ingestion, thumbnails, text extraction, OCR, progress and retry | Process a mixed scan and digital issue, interrupt a worker and resume without duplicate pages |
| 3. Operator workflow | Multi-region editing, reading order, category management, tags, locations, autosave and corrections | Clip a story across columns and pages and verify text order, attribution and geometry |
| 4. Review and discovery | Login, roles, review history, published versions, filtered search and clipping exports | Return and approve a draft, find it by keyword, then edit it without exposing the new draft |
| 5. Events and reports | Cross-publication event timelines, category and district reports, PDF collections | Link two articles to one event, verify two stories and one event, export with both attributions |
| 6. Pilot | Production configuration, permission tests, monitoring, backups, load testing and operator feedback | Run a representative daily batch, recover a backup and confirm users cannot access another workspace's files |

**Upload acceptance tests.** Accept 20 valid PDFs of exactly 10,000,000 bytes each. Reject 21 files, concurrent overbooking, empty files, an oversized stream with no declared length, a renamed non-PDF and an encrypted PDF. Simulate malware, incomplete scans, scanner outages and object substitution. Verify no blocked file becomes a source or reaches normal processing. In a mixed batch verify valid files continue and a wrong edition or unrelated PDF requires review. Run these checks before accepting real uploads.

**Source integrity acceptance test.** Upload two different 12-page PDFs with identical filenames and printed labels. Verify each has 12 distinct stored masters and thumbnails. Join pages 2 and 7 of A successfully. Reject an attempt to attach a page of B to A through both the API and a direct database insert. Replace A with a corrected version while an export is queued and verify the export still uses the old images. Remove one test image and confirm recovery from the original PDF.

**Classification acceptance test.** Reject submission with zero or two primary categories. Verify the example appears under the Accident parent and Agriculture, only under Accident in primary-only mode, and once in the combined result. Deactivate a used category and check that historical assignments remain visible. Changing a draft's categories must leave published search and reports unchanged until approval.

Use internal test data until authentication and authorization are in place. Automate unit tests for geometry and state transitions, integration tests against PostgreSQL and storage, and browser tests for the complete workflow. Include rotated pages, tiny type, overlapping columns, mixed scripts, duplicate uploads, expired links and simultaneous edits.

## Automatic clipping acceptance criteria

Run the same extraction on samples and scanned uploads. Check for a headline, body text, category suggestion, page coordinates and server-rendered crop. Review uncertain and unclassified stories manually. Report empty pages and failed jobs separately. Retrying must preserve edits and avoid duplicate candidates. Only an explicit approval moves a story to the approved library. Reject stale or cross-source edits.

Start with line geometry and keyword rules. OCR confidence measures character recognition only. Evaluate article recall, split and merge errors, crop completeness, category precision and review time on labelled real editions in each target language. Compare a trained layout detector, multilingual classifier and automatic cross-page continuation matching against this baseline. Preserve versioned corrections for evaluation.

## Automated monitoring extension

After the pilot, use reviewed stories to evaluate client matching.

1. Match only approved stories for client distribution.
2. Store client profiles, saved searches, inclusion and exclusion terms, language filters and publication scope. Match candidates for internal review and recheck corrected text on approval.
3. Deduplicate matches by client, rule and revision. Group similar syndicated stories while preserving each publication reference.
4. Provide a client library with explicit grants per clipping. Add scheduled digests only for configured recipients and permitted content. Record delivery status and retries.
5. Measure missed articles, false matches and operator correction time against a manually labeled sample before expanding automation.

## Suggested repository

```text
apps/web/             Next.js interface
services/api/         FastAPI application and business rules
services/validation/  Quarantine scanning and PDF inspection
services/processing/  Rendering, extraction and OCR workers
services/export/      PDF and image jobs
packages/contracts/   API schemas and event payloads
packages/geometry/    Region definitions and shared test fixtures
db/migrations/        Schema changes
infra/                Local stack and deployment configuration
tests/e2e/            Browser flows and sample issues
```
