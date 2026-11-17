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
from .internal.document_converter import extract_docx_plain_text
from .internal.pdf_extractor import (
    ExtractedQuestionDraft,
    ExtractedSectionDraft,
    PdfExtractionArtifact,
    extract_pdf_exam_structure,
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
    ensure_default_parser_definitions,
    extract_exam_structure_from_asset,
    get_extraction_run,
    get_extraction_run_structure,
    list_document_versions,
    register_and_ingest_document,
    reprocess_extraction_run,
    start_document_extraction,
)
from .internal.study_guide import StudyGuideBlock, StudyGuideSplit, split_study_guide, split_theory_blocks
from .internal.tcvn3 import repair_tcvn3_text
from .internal.web.html_content import to_content
from .internal.web.links import DiscoveredLink, discover_links
from .internal.web.mathml import mathml_to_latex
from .internal.web.models import FollowRule, ParsedPage, ParsedQuestion, Seed, SiteConfig, TocRules
from .internal.web.plain_math import has_plain_math, normalize_plain_math
from .internal.web.site_configs import parse_site_page, site_config, site_configs
from .internal.web.sites.base import all_parsers as all_site_parsers

__all__ = [
    "DiscoveredLink",
    "FollowRule",
    "ParsedPage",
    "ParsedQuestion",
    "Seed",
    "SiteConfig",
    "TocRules",
    "all_site_parsers",
    "discover_links",
    "has_plain_math",
    "mathml_to_latex",
    "normalize_plain_math",
    "parse_site_page",
    "site_config",
    "site_configs",
    "to_content",
    "repair_tcvn3_text",
    "StudyGuideBlock",
    "StudyGuideSplit",
    "extract_docx_plain_text",
    "split_study_guide",
    "split_theory_blocks",
    "BULK_IMPORT_MAX_QUESTIONS",
    "BULK_IMPORT_TEMPLATE_MEDIA_TYPES",
    "BulkImportFileError",
    "ParsedImportQuestion",
    "bulk_import_template",
    "parse_bulk_import_file",
    "validate_import_question",
    "ExtractedQuestionDraft",
    "ExtractedSectionDraft",
    "PdfExtractionArtifact",
    "extract_exam_structure_from_asset",
    "extract_pdf_exam_structure",
    "DEFAULT_OCR_CHAR_THRESHOLD",
    "MAX_DOCUMENT_XML_BYTES",
    "DocumentFormat",
    "DocumentNotFoundError",
    "DocumentUploadView",
    "DocumentVersionSummary",
    "DocumentXmlTooLargeError",
    "ExtractionRun",
    "ExtractionRunContextView",
    "ExtractionRunNotFoundError",
    "ExtractionRunView",
    "LibreOfficeJobSpec",
    "ParserDefinition",
    "ParserRoutingError",
    "ParserStrategy",
    "ParserValidationError",
    "RoutingDecision",
    "build_libreoffice_job_spec",
    "ensure_default_parser_definitions",
    "get_extraction_run",
    "get_extraction_run_structure",
    "guard_docx_xml_size",
    "list_document_versions",
    "plan_page_reprocess_run",
    "register_and_ingest_document",
    "reprocess_extraction_run",
    "route_document_parser",
    "start_document_extraction",
]
