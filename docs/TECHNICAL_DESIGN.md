# RepCheck — Technical Design (Authentication / Replica Detection Pipeline)

**Purpose**: RepCheck ingests user-submitted watch photos and returns a structured assessment (authentic / suspicious / likely fake) with confidence, rationale, and next-photo requests. This design emphasizes **repeatability**, **explainability**, **scalability**, and **continuous improvement** via a replica-tells knowledge base.

---

## 0) High-Level Architecture

### Core Services
- **API Gateway** (REST/GraphQL)
  - Auth, user/session, request intake, rate limits
- **Ingestion Service**
  - Uploads, image normalization, EXIF handling, de-duplication
- **Orchestrator / Workflow Engine**
  - Controls multi-pass analysis; routes to LLM/Vision and KB lookups
- **Vision/LLM Adapter**
  - Encapsulates prompt templates, model selection, retries, tool outputs
- **Knowledge Base (Replica Tells DB)**
  - Structured tells by brand/model/reference + evidence
- **Scoring & Decision Service**
  - Converts extracted signals into confidence score + verdict
- **Response Composer**
  - Human-friendly explanation + photo requests + citations
- **Admin & Community Portal**
  - Contribution workflow, review/merge, tell versioning

### Storage
- **Object store**: original images + generated crops + thumbnails + annotated overlays
- **Relational DB (Postgres)**: submissions, analysis runs, tells, contributions, audit logs
- **Cache**: Redis for request-level caching, rate-limit counters, job state
- **Vector index (optional)**: for retrieval of similar past cases / tells based on embeddings

### Queue
- **Message queue**: SQS/RabbitMQ/Kafka
  - `analysis.jobs` (main)
  - `analysis.subtasks` (crop/detail)
  - `kb.reindex` (optional)

---

## 1) Image Analysis Pipeline Design

### 1.1 Ingestion & Pre-processing

**Goals**: maximize signal quality while keeping a forensic chain-of-custody.

Steps per image:
1. **Persist original** (immutable) in object store.
2. **Compute hashes**:
   - `sha256_bytes` for exact match
   - `phash`/`dhash` for near-duplicate detection
3. **Normalize**:
   - create a standard working copy: sRGB, max dimension (e.g., 2048px), JPEG quality ~90
   - keep original metadata separately; do not strip for internal processing
4. **Quality diagnostics** (cheap CV):
   - blur score (variance of Laplacian)
   - brightness/contrast histogram
   - detected face/person? (for privacy warnings)
   - watch presence / bounding boxes (if you have a detector)
5. **Automatic cropping candidates** (if detector available):
   - whole watch
   - dial region
   - date window
   - rehaut/inner bezel
   - crown + crown guards
   - clasp, bracelet links, engravings

Output of pre-processing:
- `image_asset` records (original + normalized)
- `crop_asset` records for each candidate crop
- `quality_report`

### 1.2 Prompting for Maximum Accuracy (GPT-4 Vision)

#### Principles
- **Constrain the task**: model should (a) describe observable features, (b) match to reference, (c) identify inconsistencies.
- **Separate observation from interpretation**: force a two-stage reasoning output.
- **Ask for uncertainty explicitly**: model must call out what cannot be seen.
- **Use structured outputs**: JSON schema to avoid rambling.
- **Cross-check**: multi-pass with targeted follow-ups on uncertain high-impact areas.

#### Canonical Output Schema (JSON)
Each pass returns a strict JSON object:
```json
{
  "watch_count": 1,
  "suspected_brand": "Rolex",
  "suspected_model": "Submariner",
  "suspected_reference": "126610LN",
  "confidence_brand_model": 0.0,
  "observations": {
    "dial": ["..."] ,
    "hands": ["..."],
    "markers": ["..."],
    "date": ["..."] ,
    "bezel": ["..."],
    "rehaut": ["..."],
    "case": ["..."],
    "crown": ["..."],
    "bracelet": ["..."],
    "clasp": ["..."],
    "engraving_serial": ["..."],
    "movement": ["..."],
    "packaging_papers": ["..."]
  },
  "red_flags": [
    {
      "tell_code": "ROLEX.SUB.DATE_CYCLOPS_MAG",
      "description": "Cyclops magnification appears low vs expected.",
      "severity": "high",
      "visibility": "clear|partial|uncertain",
      "evidence": "Describe exactly what is seen in the image",
      "needs_more_photos": true
    }
  ],
  "green_flags": [
    {
      "tell_code": "ROLEX.SUB.REHAUT_ENGRAVING_ALIGNMENT",
      "description": "Rehaut engraving alignment appears consistent.",
      "visibility": "partial",
      "evidence": "..."
    }
  ],
  "image_quality": {
    "lighting": "good|mixed|poor",
    "focus": "sharp|soft|blurry",
    "angle": "front|tilted|side|unknown",
    "occlusions": ["glare", "hand", "reflection"],
    "notes": "..."
  },
  "missing_views": ["straight-on dial", "crown side", "clasp engraving"],
  "model_notes": "If reference uncertain, list top 3 candidates and why.",
  "pass_confidence": 0.0
}
```

#### Prompt Template (Pass 1: Global Scan)
System/Developer message (conceptual):
- Role: expert watch authenticator; must be conservative.
- Output: JSON only, valid, no extra text.
- Must separate **observations** (what is visible) from **flags** (interpretation).

User content (example):
- Provide brand/model hypothesis candidates.
- Provide required photo list.

**Pass 1 instruction block** (core):
1. Count watches present.
2. Identify probable brand/model/reference (top 3 if unsure).
3. List visible features by component.
4. Flag anything inconsistent with the probable reference.
5. State what cannot be verified due to view/quality.

#### Prompt Template (Pass 2: Targeted Detail Focus)
Inputs:
- The best crop(s) for a high-impact area (e.g., date window, rehaut).
- The Pass 1 JSON.
- A shortlist of relevant tells from the DB for the candidate reference.

Instructions:
- Verify/deny each tell with `visibility` and `evidence`.
- Do **not** invent details; if unclear, mark uncertain and request specific photo.

#### Prompt Template (Pass 3: Adversarial Consistency Check)
Purpose: reduce hallucination and overconfidence.
- Provide the model with its own earlier output and ask:
  - “List the top 5 ways your conclusion could be wrong given the images.”
  - “What additional photo would most reduce uncertainty?”

### 1.3 Multi-Pass Analysis Strategy

**Workflow** (per submission):
1. **Pass 0 (CV diagnostics)**: blur/lighting, detect watch bbox, create crops.
2. **Pass 1 (Global scan)**: overall ID + initial flags.
3. **KB Retrieval**:
   - Use candidate brand/model/reference to fetch relevant tells.
   - Also fetch generic tells for brand family (e.g., “Rolex cyclops mag”).
4. **Pass 2 (Tell verification)**:
   - For each high-severity tell, run a focused prompt on the best crop.
   - Limit to N subtasks (cost cap), prioritize by expected information gain.
5. **Pass 3 (Consistency + calibration)**:
   - Reconcile contradictions.
   - Produce final structured signals for scoring.

**Prioritization heuristic** (information gain):
- High severity tells + high visibility areas + high discriminative power.
- Avoid spending on areas not present (e.g., movement if no caseback photo).

### 1.4 Confidence Scoring (0–100%)

RepCheck should output **two scores**:
1. **Authenticity confidence** (0–100): how likely the watch is authentic.
2. **Assessment confidence** (0–100): how confident the system is in its *own* determination given image quality/completeness.

This separates “likely fake” from “insufficient data.”

#### Signal Model
Represent evidence as weighted signals:
- `green_flags`: authentic-consistent signals
- `red_flags`: replica-consistent signals
- `unknowns`: critical checks not possible

Each tell has metadata from the KB:
- `severity_weight` (0–1)
- `discriminative_power` (0–1)
- `false_positive_risk` (0–1)

##### Example scoring
- Start with prior by brand/model prevalence (optional; default 50/50).
- Compute `evidence_score`:
  - For each verified red tell: add `+w * visibility_factor`
  - For each verified green tell: subtract `-w * visibility_factor`
  - For unknown critical tells: add uncertainty penalty

Map to 0–100 authenticity via logistic transform:
- `p_auth = sigmoid(-evidence_score)` (more red evidence → lower p_auth)
- `authenticity_confidence = round(100 * p_auth)`

Compute `assessment_confidence` from:
- image quality (blur/lighting/angle)
- coverage of required views
- fraction of high-severity tells with clear visibility

#### Calibration & Guardrails
- **Cap confidence** if key views are missing (e.g., never exceed 80 if only 1 low-quality image).
- **Downweight** tells with high false-positive risk.
- Maintain a small holdout dataset to periodically recalibrate weights.

### 1.5 Edge Case Handling

#### Poor lighting / blur
- Detect via quality metrics.
- Return: “Cannot verify X due to blur/glare.”
- Request: macro close-up, indirect light, no flash.

#### Partial views
- If critical components missing (dial, rehaut, clasp engravings), reduce assessment confidence and request the missing angles.

#### Multiple watches in one image
- Require disambiguation:
  - Detect `watch_count > 1` → ask user to upload separate photos per watch.
  - If possible, assign per-watch bounding boxes and run separate analysis jobs.

#### Non-watch images / memes / packaging only
- Classify “no watch detected” or “insufficient evidence.”
- Provide instructions to upload dial + side + clasp + serial if available.

#### Frankenwatches / modded
- Add verdict class “inconclusive / modified.”
- Explain: parts appear inconsistent across references; recommend professional inspection.

---

## 2) Replica Detection Database Schema

### 2.1 Goals
- Normalize tells across brands/models while allowing **reference-specific variants**.
- Provide **fast retrieval** by brand/model/reference and component.
- Support **versioning** and **community contribution** with moderation.
- Capture **evidence**: photos, citations, and rationale.

### 2.2 Relational Schema (Postgres)

#### Core Entities

**brands**
- `id (pk)`
- `name` (unique)
- `aliases` (text[])

**models**
- `id (pk)`
- `brand_id (fk brands)`
- `name`
- `aliases` (text[])
- unique `(brand_id, name)`

**references** (optional but recommended)
- `id (pk)`
- `model_id (fk models)`
- `reference_code` (e.g., 126610LN)
- `years` (int4range)
- `notes`
- unique `(model_id, reference_code)`

**components** (controlled vocabulary)
- `id (pk)`
- `name` (e.g., dial, hands, bezel, rehaut, case, crown, bracelet, clasp, movement, caseback)
- `parent_component_id` (nullable) for hierarchy

#### Tells

**tells** (canonical tell definition)
- `id (pk)`
- `tell_code` (unique; stable identifier)
- `title`
- `component_id (fk components)`
- `description` (what to check)
- `why_it_matters` (short explanation)
- `severity` (enum: low/medium/high)
- `discriminative_power` (0..1)
- `false_positive_risk` (0..1)
- `created_at`, `created_by`

**tell_applicability** (scope mapping)
- `id (pk)`
- `tell_id (fk tells)`
- `brand_id (nullable)`
- `model_id (nullable)`
- `reference_id (nullable)`
- `priority` (int; higher means more important for that scope)
- `notes`

Rules:
- A tell can apply broadly (brand-level) or narrowly (reference-level).
- Retrieval logic selects the most specific scopes available.

**tell_versions** (version tracking)
- `id (pk)`
- `tell_id (fk tells)`
- `version` (int)
- `change_summary`
- `fields_snapshot` (jsonb) — full tell content at that version
- `created_at`, `created_by`

**tell_evidence** (citations/images)
- `id (pk)`
- `tell_id (fk tells)`
- `type` (enum: url, image_asset, document)
- `uri` (text)
- `caption`
- `source_quality` (enum: official, trusted_expert, community, unknown)
- `created_at`

#### Cases & Analysis Linking

**submissions**
- `id (pk)`
- `user_id`
- `created_at`
- `status` (queued/running/completed/failed)
- `declared_brand_model` (text nullable)

**image_assets**
- `id (pk)`
- `submission_id (fk submissions)`
- `object_uri`
- `sha256`
- `phash`
- `width`, `height`, `mime`
- `kind` (original|normalized|crop|overlay)
- `created_at`

**analysis_runs**
- `id (pk)`
- `submission_id (fk submissions)`
- `model_name`
- `prompt_version`
- `started_at`, `ended_at`
- `result_json` (jsonb)
- `authenticity_confidence` (int 0..100)
- `assessment_confidence` (int 0..100)
- `verdict` (authentic|suspicious|likely_fake|inconclusive)

**analysis_tell_hits** (which tells were evaluated)
- `id (pk)`
- `analysis_run_id (fk analysis_runs)`
- `tell_id (fk tells)`
- `direction` (enum: green|red|unknown)
- `visibility` (enum: clear|partial|uncertain|not_present)
- `severity_at_time` (copied)
- `weight_at_time` (numeric)
- `evidence_text`
- `image_asset_id` (nullable)

### 2.3 Indexing Strategy

High-frequency queries:
- By candidate `brand/model/reference` to fetch tells.
- By `tell_code`.
- By `component` for targeted checks.

Suggested indexes:
- `tells(tell_code)` unique
- `tell_applicability(reference_id, priority desc)`
- `tell_applicability(model_id, priority desc)`
- `tell_applicability(brand_id, priority desc)`
- `tells(component_id, severity)`
- `image_assets(sha256)` unique
- `image_assets(phash)` (btree or gist w/ extension, or store as bigint)
- `analysis_runs(submission_id, ended_at desc)`
- `analysis_tell_hits(analysis_run_id)`

### 2.4 Version Tracking for Tell Updates

Mechanism:
- Writes to `tells` are append-only via application service.
- Any update creates:
  - new `tell_versions` record
  - updates current row in `tells`

Benefits:
- Reproducible historical analyses: `analysis_tell_hits` stores severity/weight at time.
- Auditability for community edits.

### 2.5 Community Contribution System

#### Tables

**contributors**
- `id (pk)`
- `user_id` (nullable if external)
- `display_name`
- `reputation` (int)

**tell_proposals**
- `id (pk)`
- `proposed_by (fk contributors)`
- `status` (draft|submitted|under_review|accepted|rejected)
- `proposed_tell_json` (jsonb)
- `target_scope` (brand/model/reference)
- `created_at`, `submitted_at`

**proposal_reviews**
- `id (pk)`
- `proposal_id (fk tell_proposals)`
- `reviewer_id (fk contributors)`
- `vote` (accept|reject|needs_changes)
- `comments`
- `created_at`

#### Workflow
1. Contributor submits tell/proposed update + evidence.
2. Automated checks:
   - duplicate tell_code similarity
   - missing fields
   - evidence source quality
3. Moderator review:
   - require ≥2 accept votes for high severity tells
4. On accept:
   - create/update `tells` + `tell_versions`
   - link `tell_evidence`
   - update contributor reputation

---

## 3) Bot Response Strategy

### 3.1 Verdict Decision Tree

Inputs:
- `authenticity_confidence` (AC)
- `assessment_confidence` (QC)
- High-severity red tells count with clear visibility
- Missing critical views

Recommended thresholds (tunable):
- **Authentic**: AC ≥ 85 and QC ≥ 70 and no high-severity red tells (clear)
- **Suspicious**: 40 < AC < 85 OR QC < 70 with some mixed signals
- **Likely Fake**: AC ≤ 40 OR ≥1 high-severity red tell with clear visibility and corroboration
- **Inconclusive**: QC < 40 (too little / too poor quality), regardless of AC

Corroboration rule:
- Avoid “Likely Fake” solely on one low-quality tell with high FP risk.

### 3.2 Response Composition

Response should include:
- **Verdict** + both confidence scores (authenticity vs assessment quality)
- **Top 3 reasons** (clear, image-grounded)
- **What we could not verify**
- **Next photos requested** (ranked by information gain)
- **Safety note**: recommend professional verification for high-value pieces

Example structure:
- Verdict: Suspicious
- Authenticity confidence: 55/100
- Assessment confidence (photo coverage/quality): 60/100
- Key observations
- Key red/green tells with evidence
- Requested photos (very specific)

### 3.3 When to Request Additional Photos

Always request more photos when:
- QC < 70 OR missing any critical views for that reference.

**Critical views** (generic):
- Straight-on dial (no glare)
- Crown side profile
- Clasp/bracelet engravings
- Rehaut / serial (if applicable)
- Lume shot (optional)
- Movement/caseback (only if user can safely open; otherwise skip)

**Instruction quality**:
- ask for macro focus, indirect light, multiple angles
- specify distance and framing (fill 70% of frame)

### 3.4 Appeal / Dispute Flow

Use cases:
- User disagrees or provides proof (receipt, AD papers)
- High-stakes: expensive watch, potential defamation

Flow:
1. User clicks “Dispute” or replies “appeal”.
2. Bot requests additional evidence:
   - more photos as above
   - optionally purchase channel info (AD vs grey market)
3. Re-run analysis as new `analysis_run` linked to same submission.
4. If still likely fake and user escalates:
   - route to **human expert review queue** (paid or internal)
5. Log outcomes to improve calibration.

---

## 4) Scalability Architecture

### 4.1 Queue System for Image Processing

Recommended pattern: **job + subtasks**
- `AnalysisJob(submission_id)`
  - creates subtasks: `GlobalScan`, `TellCheck(dial)`, `TellCheck(date)`, etc.

Orchestrator:
- picks subtasks based on cost/priority budget
- merges results

Concurrency controls:
- per-user and global concurrency limits
- separate queues for paid vs free tier

### 4.2 Rate Limiting Strategy

At API gateway:
- token bucket per user
- separate limits for:
  - uploads/day
  - analysis jobs/hour
  - max images per submission

At LLM adapter:
- enforce model RPM/TPM limits
- exponential backoff on 429/5xx

### 4.3 Caching for Repeated Analyses

Cache layers:
1. **Image hash cache**:
   - if exact same `sha256` appears, reuse pre-processing and optionally prior analysis signals
2. **Near-duplicate cache** (phash distance threshold):
   - reuse crops/quality; still run a lighter check
3. **KB retrieval cache**:
   - tells list for (brand/model/reference) cached in Redis with version key

Cache invalidation:
- key includes `kb_version` (monotonic) so tell updates automatically invalidate retrieval cache.

### 4.4 Cost Optimization (API Usage)

Controls:
- **Budget per submission** (e.g., $0.10 free tier, $0.50 paid)
- **Adaptive passes**:
  - stop early if Pass 1 indicates “no watch detected”
  - stop early if strong likely-fake with high QC and corroboration
- **Crop-based prompting**:
  - send smaller, relevant crops rather than full-res images repeatedly
- **Batching** (where supported):
  - analyze multiple crops in one call with multi-image input, but keep prompts strict
- **Model tiering**:
  - cheaper model for Pass 1 classification; premium for Pass 2 verification
- **Human-in-the-loop only when needed**

Observability:
- track per-submission cost, tokens, retries, latency
- alert on cost anomalies

---

## 5) Implementation Notes (Practical Defaults)

### 5.1 Prompt Versioning
- Store `prompt_version` alongside `analysis_runs`.
- Maintain prompt templates in code with semantic versioning (e.g., `vision-auth-v1.3.0`).

### 5.2 Safety / Legal
- Avoid definitive claims when QC is low.
- Provide disclaimers: “photo-based assessment; not a guarantee.”
- Avoid storing unnecessary personal data in EXIF.

### 5.3 Testing
- Maintain a labeled evaluation set:
  - authentic, replica, modded, inconclusive
  - multiple brands and common scam patterns
- Regression tests on:
  - prompt changes
  - tell weight changes
  - KB updates

---

## 6) API Contracts (Minimal)

### Submit for analysis
`POST /v1/submissions`
- multipart images[]
- optional declared brand/model

Response:
- submission_id
- status

### Get result
`GET /v1/submissions/{id}`
Response:
- verdict
- authenticity_confidence
- assessment_confidence
- reasons (top)
- missing_views
- requested_photos
- analysis_trace_id

---

## 7) Appendix — Photo Request Templates

- **Dial (straight-on)**: “Hold the camera parallel to the dial, fill most of the frame, no flash, bright indirect light.”
- **Rehaut/inner bezel**: “Angle slightly to capture the inner engraving; take 3 shots around the dial.”
- **Crown side**: “Side profile showing crown and guards; focus on crown logo and case shape.”
- **Clasp/bracelet**: “Close-up of clasp engravings and link fitment; include inside clasp if possible.”

---

**End of document.**
