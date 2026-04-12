# Building the Phase 2 PDF from `Phase2_TrackA_Report.md`

The canonical report source is **`docs/Phase2_TrackA_Report.md`**. Pick one method:

## Option A — Pandoc (good for submission)

Install [Pandoc](https://pandoc.org/) (e.g. `brew install pandoc`). For PDF you also need a PDF engine:

- **macOS (recommended):** `brew install --cask basictex` (or MacTeX), then:

```bash
cd "/Users/saikarthik/Documents/MISM/Agentic AI/AeroMind"
pandoc docs/Phase2_TrackA_Report.md -o docs/Phase2_TrackA_Report.pdf \
  --pdf-engine=pdflatex \
  -V geometry:margin=1in \
  -V fontsize=11pt \
  --toc
```

- If `pdflatex` is missing, install BasicTeX or use Option B/C.

**Mermaid:** Default Pandoc does not render Mermaid diagrams. The report includes **§1.2 Print-friendly architecture** for the same content. To get rendered diagrams, export from VS Code (below) or paste the Mermaid into [mermaid.live](https://mermaid.live) and insert the PNG into a copy of the document.

## Option B — VS Code / Cursor “Markdown PDF” extension

1. Install the **Markdown PDF** extension.
2. Open `docs/Phase2_TrackA_Report.md`.
3. Command Palette → **Markdown PDF: Export (pdf)**.

Review the PDF; Mermaid rendering depends on the extension.

## Option C — Print from preview

Open the Markdown preview, **Print → Save as PDF** (diagrams may not render).

## Option D — Script → HTML → PDF (no LaTeX required)

From the repo root:

```bash
./scripts/build_phase2_pdf.sh
```

If no PDF engine is installed, this writes **`docs/Phase2_TrackA_Report.html`**. Open it in a browser and use **Print → Save as PDF**. After installing BasicTeX, the same script generates **`docs/Phase2_TrackA_Report.pdf`** directly.

## Before submitting

1. Replace **`[Your Name]`** in the YAML header of the report.
2. Attach **one real trace**: export JSON from `GET /v1/workflows/{workflow_id}/trace` (redact secrets) or screenshot Swagger `/docs` + responses.
3. Merge the PDF with any separate cover sheet your course requires.
