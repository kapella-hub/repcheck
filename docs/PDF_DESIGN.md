# RepCheck PDF Report — Design Spec

**Goal:** The paid report should feel like a real deliverable (worth $3), be easy to screenshot/share, and still read cleanly on a phone.

This spec describes the visual system implemented in `src/repcheck/services/pdf_generator.py`.

---

## 1) Brand principles

- **Professional, not precious:** clean layout, strong hierarchy, minimal decoration.
- **Evidence-first:** bullets and visible tells beat long paragraphs.
- **Conservative language:** never “guaranteed / proven / 100%”.
- **Shareable by default:** subtle watermark + report ID on every page.

---

## 2) Page & layout

- **Page size:** US Letter (8.5" × 11")
- **Margins:** 0.7" all around
- **Grid:** single column with full-width panels; occasional 2-column rows

### Section order (page 1)

1. **Header**
   - RepCheck wordmark (text-based)
   - Report ID
   - Date
2. **Watch info**
   - Brand / Model / Reference (3 columns)
3. **Summary**
   - Verdict badge (left)
   - Two confidence bars (right)
4. **Key findings**
   - Bullet list (2–8 bullets ideal)
5. **What would increase confidence** (only if missing views exist)
   - Bullet list of requested angles
6. **Model notes** (optional)

### Footer (every page)

- Divider line
- Disclaimer: “Photo-based assessment. Not a guarantee. RepCheck is not affiliated with any watch manufacturer.”
- Page number

---

## 3) Typography

**Default fonts (ReportLab built-ins):**
- Headings: `Helvetica-Bold`
- Body: `Helvetica`

**Optional (best-effort):**
- If available on the host, `DejaVuSans` is registered for better unicode coverage.

### Type scale

- H1 / Wordmark: 18pt bold
- Section title (H2): 12pt bold
- Body text: 10.5pt regular
- Label / meta: 9pt regular (muted)
- Footer: 8.5pt regular (muted)

---

## 4) Color system

All colors are hex.

### Neutrals
- Ink (text): `#111827` (gray-900)
- Muted: `#6B7280` (gray-500)
- Border: `#E5E7EB` (gray-200)
- Panel background: `#F9FAFB` (gray-50)

### Brand
- RepCheck Blue: `#2563EB` (blue-600)

### Verdict colors
- **Authentic:** `#16A34A` (green-600)
- **Suspicious:** `#F59E0B` (amber-500)
- **Likely Fake:** `#DC2626` (red-600)
- **Inconclusive:** `#6B7280` (gray-500)

---

## 5) Components

### 5.1 Wordmark / “logo”

Text-based to avoid bundling assets in the MVP:

- **Rep** in brand blue
- **Check** in ink

This keeps the PDF generator self-contained and reliable.

### 5.2 Verdict badge

A rounded badge with:
- Left colored pill containing a glyph:
  - Authentic: `✓`
  - Suspicious: `⚠`
  - Likely Fake: `✗`
  - Inconclusive: `?`
- “Verdict” label + verdict text in the verdict color

### 5.3 Confidence visualization

Two horizontal bars:
- **Authenticity confidence** (0–100)
- **Assessment confidence (photo quality/coverage)** (0–100)

Bars use a light gray track (`#E5E7EB`) and a colored fill.

### 5.4 Findings panel

- Full-width light panel
- Bullet list using “•” glyph
- Keep bullets concrete: “what is visible” + “why it matters”

### 5.5 Watermark

- Diagonal “RepCheck” on every page
- Includes report ID
- Very low opacity (alpha ~0.045)

**Purpose:** brand reinforcement + viral sharing without ruining readability.

---

## 6) Layout mockups (ASCII)

```
┌─────────────────────────────────────────────────────────────┐
│ RepCheck                                Report ID: RC-...   │
│                                         Date: 2026-02-21    │
├─────────────────────────────────────────────────────────────┤
│ Watch                                                       │
│ [ Brand ] [ Model ] [ Reference ]                           │
│                                                             │
│ Summary                                                     │
│ ┌──────────────┐  Authenticity confidence: 72%  ███████░░░  │
│ │ ✓  Verdict   │  Assessment confidence:  64%  ██████░░░░   │
│ │   Authentic  │                                            │
│ └──────────────┘                                            │
│                                                             │
│ Key findings                                                │
│ • Dial printing looks clean at 6 o’clock…                    │
│ • Cyclops magnification appears low vs expected…             │
│ • Rehaut alignment cannot be verified from this angle…       │
│                                                             │
│ What would increase confidence                               │
│ • Straight-on dial, no glare                                 │
│ • Crown side profile                                         │
│ • Clasp engravings                                           │
│                                                             │
│ Model notes                                                  │
│ (optional paragraph)                                         │
│                                                             │
│ ----------------------------------------------------------- │
│ Photo-based assessment…                          Page 1      │
└─────────────────────────────────────────────────────────────┘
```

---

## 7) Example verdict copy (paid tone)

- **Authentic:** “Consistent with authentic examples based on visible tells.”
- **Suspicious:** “Some details are inconsistent or uncertain; more photos could change this.”
- **Likely Fake:** “Multiple replica-consistent tells are visible. Treat as high risk.”
- **Inconclusive:** “Photo quality/coverage is insufficient to make a reliable call.”

---

## 8) Implementation notes

- PDF generation should be deterministic and robust (no dependence on external assets).
- Treat all free-form strings as unsafe for XML and escape them before inserting into `Paragraph`.
- Never throw on missing optional fields — show “—” instead.
