"""Write small PDF and PPTX files for the benchmark corpus and scaling runs.

Uses ReportLab and python-pptx, so the benchmark needs the ``dev`` extra.
PDFs are byte-reproducible (ReportLab ``invariant=1``); PPTX files are not,
because python-pptx stamps ZIP entries with the current time. That is why the
evaluation corpus is committed and checked against hashes in its manifest.
"""

import textwrap
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pptx import Presentation
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

LINE_WIDTH = 85  # characters per PDF line, so text stays on the page
LINE_HEIGHT = 16


@dataclass(frozen=True)
class SlideSpec:
    title: str
    body: str
    notes: str = ""


def write_pdf(path: Path, pages: Sequence[str], title: str) -> Path:
    """One page per string; lines are wrapped so text stays inside the page."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = Canvas(str(path), pagesize=letter, invariant=1)
    pdf.setTitle(title)
    pdf.setAuthor("SlideFind benchmark")
    for page in pages:
        row = 0
        for paragraph in page.split("\n"):
            for line in textwrap.wrap(paragraph, LINE_WIDTH) or [""]:
                pdf.drawString(72, 720 - LINE_HEIGHT * row, line)
                row += 1
        pdf.showPage()
    pdf.save()
    return path


def write_pptx(path: Path, slides: Sequence[SlideSpec], title: str) -> Path:
    """Slides on the 'Title and Content' layout, with optional speaker notes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    presentation = Presentation()
    presentation.core_properties.title = title
    presentation.core_properties.author = "SlideFind benchmark"
    for spec in slides:
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        title_shape = slide.shapes.title
        assert title_shape is not None
        title_shape.text_frame.text = spec.title
        slide.placeholders[1].text_frame.text = spec.body
        if spec.notes:
            notes_frame = slide.notes_slide.notes_text_frame
            assert notes_frame is not None
            notes_frame.text = spec.notes
    presentation.save(str(path))
    return path
