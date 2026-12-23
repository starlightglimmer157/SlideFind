"""Build PDF and PPTX test documents on demand.

Parser tests need many small, specific documents (image-only pages, encrypted
files, grouped shapes, reordered slides). Building them at test time avoids
committing more binary fixtures, and PPTX files are not byte-reproducible
anyway because python-pptx embeds timestamps.
"""

import zipfile
from collections.abc import Sequence
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.presentation import Presentation as PresentationType
from pptx.slide import Slide
from pptx.util import Inches
from reportlab.lib.pagesizes import letter
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

# A page spec of None means "a page that holds only an image".
PageSpec = str | None


def build_pdf(
    path: Path,
    pages: Sequence[PageSpec],
    title: str | None = None,
    author: str | None = None,
    user_password: str | None = None,
) -> Path:
    encrypt = (
        StandardEncryption(user_password, ownerPassword="owner")
        if user_password is not None
        else None
    )
    pdf = Canvas(str(path), pagesize=letter, invariant=1, encrypt=encrypt)
    if title is not None:
        pdf.setTitle(title)
    if author is not None:
        pdf.setAuthor(author)
    for page in pages:
        if page is None:
            image = ImageReader(Image.new("RGB", (40, 40), "red"))
            pdf.drawImage(image, 100, 400, 200, 200)
        else:
            for row, line in enumerate(page.splitlines()):
                pdf.drawString(72, 720 - 20 * row, line)
        pdf.showPage()
    pdf.save()
    return path


def new_presentation(
    title: str | None = None, author: str | None = None
) -> PresentationType:
    presentation = Presentation()
    if title is not None:
        presentation.core_properties.title = title
    if author is not None:
        presentation.core_properties.author = author
    return presentation


def add_content_slide(
    presentation: PresentationType,
    title: str | None,
    body: str | None = None,
    notes: str | None = None,
) -> Slide:
    """Slide on the 'Title and Content' layout. title=None removes the title shape."""
    slide: Slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    title_shape = slide.shapes.title
    assert title_shape is not None
    if title is None:
        title_shape._element.getparent().remove(title_shape._element)
    else:
        title_shape.text_frame.text = title
    body_shape = slide.placeholders[1]
    if body is None:
        body_shape._element.getparent().remove(body_shape._element)
    else:
        body_shape.text_frame.text = body
    if notes is not None:
        notes_frame = slide.notes_slide.notes_text_frame
        assert notes_frame is not None
        notes_frame.text = notes
    return slide


def add_blank_slide(presentation: PresentationType) -> Slide:
    slide: Slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    return slide


def add_text_box(slide: Slide, text: str, top_inches: float = 1.0) -> None:
    box = slide.shapes.add_textbox(Inches(1), Inches(top_inches), Inches(6), Inches(1))
    box.text_frame.text = text


def add_table(slide: Slide, rows: Sequence[Sequence[str]]) -> None:
    table = slide.shapes.add_table(
        len(rows), len(rows[0]), Inches(1), Inches(4), Inches(6), Inches(1.5)
    ).table
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value


def save(presentation: PresentationType, path: Path) -> Path:
    presentation.save(str(path))
    return path


def corrupt_zip_copy(source: Path, destination: Path) -> Path:
    """A truncated copy of a valid package: starts as a ZIP but is unreadable."""
    data = source.read_bytes()
    destination.write_bytes(data[: len(data) // 2])
    return destination


def zip_without_presentation(destination: Path) -> Path:
    """A valid ZIP archive that is not a PowerPoint package."""
    with zipfile.ZipFile(destination, "w") as archive:
        archive.writestr("hello.txt", "not a presentation")
    return destination
