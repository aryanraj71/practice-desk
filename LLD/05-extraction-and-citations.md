# 05 — Extraction and citations

Extraction (`backend/app/extraction/*`) is pure: it turns bytes into words-with-geometry, structure
and warnings. The pipeline stage (`backend/app/pipeline/*`) owns storage and DB writes.

## 1. One structure, three input routes

Clean text, dense tables and difficult images are handled by **different front ends** that all emit the
same `Word(text, x0, y0, x1, y1, conf, hand)` stream in page coordinates. From there one shared layout →
table → field pipeline runs, so a scanned invoice and a digital invoice produce the same schema.

```mermaid
flowchart TB
    IN["Original bytes<br/>PDF / PNG / JPEG"] --> DEEP{"Deep checks<br/>open, decrypt, pages le 60,<br/>pixels le 40 MP"}
    DEEP -->|"corrupt, encrypted, too big"| PERM["Permanent failure<br/>failed_stage = extraction"]
    DEEP -->|"ok"| PG["For each page"]
    PG --> TLQ{"Usable text layer?<br/>enough words with valid glyphs"}
    TLQ -->|"yes"| TL["PyMuPDF words + bboxes<br/>conf = 1.0, source = text_layer"]
    TLQ -->|"no, image only"| R["Render 220 dpi"]
    TLQ -->|"partly: digital text + image regions"| MIX["Text layer words<br/>+ OCR of image regions<br/>source = mixed"]
    R --> OCR["OpenCV: OSD rotation, deskew,<br/>median denoise, invert dark bars<br/>Tesseract image_to_data<br/>source = ocr"]
    MIX --> OCR
    TL --> LAY
    OCR --> LAY["Layout: recursive XY-cut<br/>bands, gutters, columns vs tables,<br/>lines and cells, reading order"]
    OCR --> HW["Handwriting: coloured-ink stroke regions"]
    HW --> HWV{"Vision configured<br/>and budget left?"}
    HWV -->|"yes"| VIS["Vision LLM on crop only<br/>prompt: transcribe or ILLEGIBLE<br/>timeout"]
    HWV -->|"no or LLMUnavailable"| INK["Ink-only re-OCR of crop"]
    VIS --> HWD{"Confident and well-formed?"}
    INK --> HWD
    HWD -->|"yes"| HWOK["handwriting legible = true<br/>warning handwritten_note"]
    HWD -->|"no"| HWBAD["legible = false, text = null<br/>warning illegible_region, severity review"]
    LAY --> TAB["Tables: header line with 3+ label cells,<br/>columns from header gaps,<br/>wrapped text joins row,<br/>summary labels end table"]
    TAB --> FLD["Fields: doc_type, invoice header,<br/>parties + GSTIN, line items, totals,<br/>sections and clauses"]
    FLD --> REC["Reconciliation: report only"]
    REC --> OUT["document_pages + extraction_results<br/>+ page PNGs"]
```

| Input type | Route | Cost | When the expensive step runs |
|------------|-------|------|------------------------------|
| Digital PDF (clean text, dense tables, 24-page agreement, 173-row register) | Text layer | ~0.05 s/page | Never |
| Scanned PDF page, PNG, JPEG, rotated photo | OCR | ~2.5 s/page | Every image-only page; OSD rotation only if confident |
| Mixed page (digital cover + handwritten log) | Text layer + OCR of image regions | ~1–3 s/page | Only on regions without text |
| Handwritten annotation | Ink region → vision LLM (optional) → ink-only OCR fallback | I/O 1–5 s/region | Only regions detected as pen ink, max `llm_max_calls_per_document = 6`, timeout `llm_timeout_seconds` |

Failure handling of the optional step: `LLMUnavailable` (not configured, timeout, HTTP error, bad
response) falls back to ink-only OCR; if that is not confident the region is flagged
`illegible_region` (`review`) and, if vision was wanted but unavailable, `vision_unavailable` (`info`).
**No value is ever invented.**

## 2. `ExtractionExport` (served by `GET …/extraction` and `…/export.json`)

```json
{
  "schema_version": "1.0",
  "document": {"id": "…", "filename": "02_timber_handwritten_scan.pdf", "workspace_id": "…",
               "mime_type": "application/pdf", "page_count": 2, "status": "ready",
               "doc_type": "invoice", "content_sha256": "…"},
  "extractor_version": "1.0",
  "pages": [{"page_no": 1, "width": 1871, "height": 2647, "rotation": 0, "source": "ocr",
             "ocr_confidence": 0.91, "transcription": "TAX INVOICE\nSupplier: …"}],
  "data": {
    "doc_type": "invoice",
    "title": {"value": "Tax Invoice", "raw": "TAX INVOICE", "status": "present", "confidence": 0.97,
              "source": {"document_id": "…", "page": 1, "bbox": [640, 120, 1230, 180], "anchor": "TAX INVOICE"}},
    "invoice": {
      "vendor": {"value": "…", "raw": "…", "status": "present", "confidence": 0.93, "source": {…}},
      "invoice_number": {…}, "date": {"value": "2026-03-14", "raw": "14/03/2026", …},
      "currency": {"value": "INR", "raw": "₹", …},
      "bill_to": {…}, "original_invoice_ref": {"value": null, "raw": null, "status": "missing", "confidence": 0, "source": null},
      "is_credit_note": false,
      "line_items": [
        {"row": 1, "sku": {…}, "description": {…}, "hsn": {…},
         "quantity": {"value": 12, "raw": "12", …}, "unit": {…},
         "unit_price": {"value": 1450.0, "raw": "1,450.00", …},
         "tax_rate": {…}, "amount": {"value": 17400.0, "raw": "17,400.00", …},
         "source": {"document_id": "…", "page": 1, "bbox": [96, 880, 1790, 930], "anchor": "…"}}
      ],
      "totals": {"subtotal": {…}, "tax": {…}, "total": {…},
                 "other_charges": [{"label": "Freight", "amount": {…}}]},
      "reconciliation": {"rows_sum": 52300.0, "expected_total": 61714.0, "displayed_total": 61914.0,
                         "difference": 200.0, "status": "mismatch",
                         "checks": ["rows_sum + tax + other_charges = expected_total", "expected_total vs displayed_total"]}
    },
    "parties": [{"role": "seller", "name": {…}, "gstin": {…}, "attributes": {}}],
    "tables": [{"page": 1, "bbox": […], "title": null, "header": ["SKU", "Description", "Qty", "Rate", "Amount"],
                "rows": [{"cells": ["NST-001", "…", "12", "1,450.00", "17,400.00"], "source": {…}}],
                "continued_from_previous_page": false}],
    "handwriting": [{"text": null, "legible": false, "confidence": 0.22, "source": {…}}],
    "sections": [{"heading": "13. Schedule C: temperature-controlled shipments", "page": 14, "source": {…}}]
  },
  "warnings": [
    {"code": "total_mismatch", "severity": "review",
     "message": "Line items + tax = 61,714.00 but the printed total is 61,914.00 (difference 200.00).",
     "source": {"document_id": "…", "page": 2, "bbox": [1200, 2210, 1790, 2260], "anchor": "Total 61,914.00"}},
    {"code": "illegible_region", "severity": "review", "message": "Handwritten note could not be read reliably.", "source": {…}}
  ]
}
```

(`{…}` abbreviates repeated `Field`/`Source` objects.)

## 3. Field, Source and Warning semantics

| Type | Shape | Rules |
|------|-------|-------|
| `Source` | `{document_id, page (1-based), bbox: [x0,y0,x1,y1] \| null, anchor: str \| null}` | Every field, row, table row, party, handwriting region and warning that refers to content has one. `anchor` is verbatim printed text so a reviewer can find it even without the overlay |
| `Field` | `{value, raw, status, confidence, source}` | `raw` = exactly as printed/OCR'd; `value` = typed parse (number, ISO date, normalised GSTIN) |
| `Field.status` | `present` | Value read and parsed |
| | `missing` | Not printed on the document ⇒ `value: null`, `source: null` |
| | `illegible` | Region exists but could not be read ⇒ `value: null`, `source` points at the region |
| | `ambiguous` | Several candidates or OCR digit confusion that changes meaning ⇒ `value` may be null, warning `ambiguous_value` |
| `Warning.severity` | `info` / `warning` / `review` | `review` = a human must look before relying on it |

**Missing ≠ zero.** A blank quantity is `{"value": null, "status": "missing"}`; `0` only appears when
`0` / `0.00` is printed. Reconciliation treats missing values as unknown (`insufficient_data`), never as 0.

### Warning codes

| Code | Raised when |
|------|-------------|
| `total_mismatch`, `subtotal_mismatch` | Computed sums differ from printed figures (> 0.5 currency units) |
| `row_arithmetic_mismatch` | `quantity × unit_price ≠ amount` on a row |
| `page_subtotal_not_total` | A "Page subtotal" / "Carried forward" figure is not the invoice total |
| `table_continues` | Table continues on the next page (rows are joined; `continued_from_previous_page=true`) |
| `credit_note` | Document is a credit note (`is_credit_note=true`, amounts reduce the original via `original_invoice_ref`) |
| `handwritten_note` | Legible handwriting transcribed |
| `illegible_region` | Region could not be read — flagged, not guessed |
| `low_ocr_confidence` | Page mean OCR confidence below threshold |
| `ambiguous_value` | Value could be read more than one way |
| `rotation_corrected` | OSD rotated the page (degrees in `rotation`) |
| `vision_unavailable` | Vision step wanted but not configured / failed |

## 4. Reconciliation: report, never correct

```text
rows_sum        = Σ line_items.amount.value             (null if any row amount missing)
expected_total  = rows_sum + tax + Σ other_charges        (null if any input missing)
displayed_total = totals.total.value                      (as printed)
difference      = displayed_total − expected_total
status          = match | mismatch | insufficient_data
```

The printed total is always returned as printed. A mismatch produces `status: "mismatch"` + a
`total_mismatch` warning whose `source` points at the printed total, so the reviewer sees both figures.

## 5. Coordinate spaces

| Page origin | `document_pages.width/height` | bbox units | Origin |
|-------------|-------------------------------|-----------|--------|
| PDF page with text layer | PDF points (e.g. 612 × 792) | points | top-left, y down (PyMuPDF convention) |
| PDF page that was OCR'd | PDF points; OCR pixel boxes are scaled by `72 / dpi` back into points | points | top-left |
| PNG / JPEG upload | Pixels of the **rotation-normalised** image (the one the viewer shows) | pixels | top-left |

`rotation` records the clockwise rotation applied to normalise. The rendered page image
(`pages/NNNN.png`) is always the normalised orientation, so the frontend overlays any bbox as
percentages: `left = x0/width`, `top = y0/height`, `w = (x1−x0)/width`, `h = (y1−y0)/height` —
independent of render DPI or screen size.

## 6. Citation mapping

```mermaid
flowchart LR
    CH["chunk<br/>document_id, page_no,<br/>bbox, anchors.line_ids"] --> CI["Answer citation n<br/>document_id, filename, page_no,<br/>quote, context, bbox"]
    CI --> LINK["Deep link<br/>/w/WS/documents/DOC?page=P&hl=x0,y0,x1,y1"]
    LINK --> AUTH["Viewer route re-authorises:<br/>GET pages, pages/P/image"]
    AUTH --> OV["Overlay hl box as % of<br/>page width/height, scroll to it,<br/>show quote + section_path"]
    OV --> ORIG["Open original:<br/>GET .../file, sandboxed inline"]
```

| Step | Data |
|------|------|
| 1. Extraction | Each `Line` keeps word boxes; each table row / clause / field knows its line ids and union bbox |
| 2. Indexing | Each chunk stores `page_no`, `bbox` (union of its lines on that page), `section_path`, `anchors = {line_start, line_end, block_ids}` and bounded `context_text` |
| 3. Retrieval | The best line(s) inside the chunk become `quote`; `context` is the enclosing section |
| 4. Answer | `citations[n] = {n, document_id, filename, page_no, chunk_id, kind, section_path, quote, context, bbox}`; answer text references `[n]` |
| 5. UI | Citation chip → deep link `?page=&hl=` → authorised page image + highlight; "Open original" streams the file |

A chunk that spans a page break is split per page so a citation always has exactly one page and one bbox.
