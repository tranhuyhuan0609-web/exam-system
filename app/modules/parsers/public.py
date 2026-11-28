"""Public API of the parsers module (A05)."""

from .internal.bulk_import import (
    MAX_QUESTIONS as BULK_IMPORT_MAX_QUESTIONS,
)
from .internal.bulk_import import (
    TEMPLATE_MEDIA_TYPES as BULK_IMPORT_TEMPLATE_MEDIA_TYPES,
)
from .internal.bulk_import import (
    BulkImportFileError,
    ParsedImportQuestion,
    bulk_import_template,
    parse_bulk_import_file,
)
from .internal.bulk_import import validate as validate_import_question
from .internal.document_converter import convert_office_bytes_to_pdf, extract_docx_plain_text
from .internal.docx_math import DocxReading, extract_docx_study_markdown, read_docx_formulas
from .internal.mtef import mtef_to_latex, replace_mathtype_objects
from .internal.pdf_extractor import (
    ExtractedQuestionDraft,
    ExtractedSectionDraft,
    PdfExtractionArtifact,
    extract_pdf_exam_structure,
    normalize_document_text,
)
from .internal.routing import (
    DEFAULT_OCR_CHAR_THRESHOLD,
    MAX_DOCUMENT_XML_BYTES,
    DocumentFormat,
    DocumentXmlTooLargeError,
    ExtractionRun,
    LibreOfficeJobSpec,
    ParserDefinition,
    ParserRoutingError,
    ParserStrategy,
    RoutingDecision,
    build_libreoffice_job_spec,
    guard_docx_xml_size,
    plan_page_reprocess_run,
    route_document_parser,
)
from .internal.service import (
    DocumentNotFoundError,
    DocumentUploadView,
    DocumentVersionSummary,
    ExtractionRunContextView,
    ExtractionRunNotFoundError,
    ExtractionRunView,
    ParserValidationError,
    docx_is_text_only,
    ensure_default_parser_definitions,
    extract_exam_structure_and_pdf_from_asset,
    extract_exam_structure_from_asset,
    get_extraction_run,
    get_extraction_run_structure,
    list_document_versions,
    register_and_ingest_document,
    reprocess_extraction_run,
    start_document_extraction,
)
from .internal.study_guide import (
    DangStudySection,
    StudyGuideBlock,
    StudyGuideSplit,
    clean_study_guide_text,
    has_broken_study_math,
    split_study_guide,
    split_study_guide_by_dang,
    split_theory_blocks,
)
from .internal.tcvn3 import repair_tcvn3_text
from .internal.web.html_content import to_content
from .internal.web.links import DiscoveredLink, discover_links
from .internal.web.mathml import mathml_to_latex
from .internal.web.models import FollowRule, ParsedPage, ParsedQuestion, Seed, SiteConfig, TocRules
from .internal.web.plain_math import has_plain_math, normalize_plain_math
from .internal.web.site_configs import parse_site_page, site_config, site_configs
from .internal.web.sites.base import all_parsers as all_site_parsers

__all__ = [
    "BULK_IMPORT_MAX_QUESTIONS",
    "BULK_IMPORT_TEMPLATE_MEDIA_TYPES",
    "DEFAULT_OCR_CHAR_THRESHOLD",
    "MAX_DOCUMENT_XML_BYTES",
    "BulkImportFileError",
    "DiscoveredLink",
    "DocumentFormat",
    "DocumentNotFoundError",
    "DocumentUploadView",
    "DocumentVersionSummary",
    "DocumentXmlTooLargeError",
    "DangStudySection",
    "DocxReading",
    "mtef_to_latex",
    "replace_mathtype_objects",
    "ExtractedQuestionDraft",
    "ExtractedSectionDraft",
    "ExtractionRun",
    "ExtractionRunContextView",
    "ExtractionRunNotFoundError",
    "ExtractionRunView",
    "FollowRule",
    "LibreOfficeJobSpec",
    "ParsedImportQuestion",
    "ParsedPage",
    "ParsedQuestion",
    "ParserDefinition",
    "ParserRoutingError",
    "ParserStrategy",
    "ParserValidationError",
    "PdfExtractionArtifact",
    "RoutingDecision",
    "Seed",
    "SiteConfig",
    "StudyGuideBlock",
    "StudyGuideSplit",
    "TocRules",
    "all_site_parsers",
    "build_libreoffice_job_spec",
    "bulk_import_template",
    "clean_study_guide_text",
    "convert_office_bytes_to_pdf",
    "discover_links",
    "docx_is_text_only",
    "ensure_default_parser_definitions",
    "extract_docx_plain_text",
    "extract_docx_study_markdown",
    "extract_exam_structure_and_pdf_from_asset",
    "extract_exam_structure_from_asset",
    "extract_pdf_exam_structure",
    "get_extraction_run",
    "get_extraction_run_structure",
    "guard_docx_xml_size",
    "has_broken_study_math",
    "has_plain_math",
    "list_document_versions",
    "mathml_to_latex",
    "normalize_document_text",
    "normalize_plain_math",
    "parse_bulk_import_file",
    "parse_site_page",
    "plan_page_reprocess_run",
    "read_docx_formulas",
    "register_and_ingest_document",
    "repair_tcvn3_text",
    "reprocess_extraction_run",
    "route_document_parser",
    "site_config",
    "site_configs",
    "split_study_guide",
    "split_study_guide_by_dang",
    "split_theory_blocks",
    "start_document_extraction",
    "to_content",
    "validate_import_question",
]
