from pathlib import Path
from shutil import copyfile

from pptx import Presentation
from pptx.util import Inches
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

FIXTURE_DIR = Path(__file__).resolve().parent
PDF_PATH = FIXTURE_DIR / "sample.pdf"
PDF_DUPLICATE_PATH = FIXTURE_DIR / "sample-duplicate.pdf"
PPTX_PATH = FIXTURE_DIR / "sample.pptx"
CORRUPT_PATH = FIXTURE_DIR / "corrupt.pdf"


def make_pdf() -> None:
    pdf = Canvas(str(PDF_PATH), pagesize=letter, invariant=1)
    pdf.setTitle("SlideFind PDF Fixture")
    pdf.drawString(72, 720, "Dijkstra finds shortest paths in a weighted graph.")
    pdf.drawString(72, 700, "Technical tokens: C++ TCP/IP O(n log n).")
    pdf.showPage()
    pdf.showPage()  # Deliberately empty second page.
    pdf.save()
    copyfile(PDF_PATH, PDF_DUPLICATE_PATH)


def make_pptx() -> None:
    presentation = Presentation()
    presentation.core_properties.title = "SlideFind PPTX Fixture"

    titled_slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    titled_slide.shapes.title.text = "Graph Search"
    body = titled_slide.placeholders[1]
    body.text = "Breadth-first search explores one level at a time."

    table = titled_slide.shapes.add_table(
        rows=2,
        cols=2,
        left=Inches(1),
        top=Inches(4),
        width=Inches(6),
        height=Inches(1.2),
    ).table
    table.cell(0, 0).text = "Algorithm"
    table.cell(0, 1).text = "Complexity"
    table.cell(1, 0).text = "Dijkstra"
    table.cell(1, 1).text = "O(E log V)"
    titled_slide.notes_slide.notes_text_frame.text = (
        "Speaker note: compare the priority queue implementations."
    )

    untitled_slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    text_box = untitled_slide.shapes.add_textbox(
        Inches(1), Inches(1), Inches(8), Inches(1)
    )
    text_box.text_frame.text = "This slide deliberately has no title placeholder."

    presentation.save(str(PPTX_PATH))


def make_corrupt_file() -> None:
    CORRUPT_PATH.write_bytes(b"This is deliberately not a valid PDF.\n")


def main() -> None:
    make_pdf()
    make_pptx()
    make_corrupt_file()


if __name__ == "__main__":
    main()
