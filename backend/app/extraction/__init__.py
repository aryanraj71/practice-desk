"""Pure extraction layer (no database, no storage): bytes in, evidence-linked structure out."""
from app.extraction.tesseract_setup import configure_tesseract

TESSERACT_CMD = configure_tesseract()

from app.extraction.extract import ExtractionError, extract_document, sniff_type  # noqa: E402
from app.extraction.models import EXTRACTOR_VERSION, SCHEMA_VERSION, ExtractionOutput, PageResult  # noqa: E402

__all__ = ["EXTRACTOR_VERSION", "SCHEMA_VERSION", "ExtractionError", "ExtractionOutput", "PageResult",
           "extract_document", "sniff_type"]
