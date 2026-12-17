from dataclasses import dataclass, field


class ProcessingError(Exception):
    """Base class for pipeline failures."""


class UnsupportedFileError(ProcessingError):
    pass


class CorruptFileError(ProcessingError):
    pass


@dataclass
class PageContent:
    page: int                      # 1-based page number, or sheet index for spreadsheets
    text: str
    method: str                    # text_layer | ocr | spreadsheet
    label: str | None = None       # sheet name
    ocr_confidence: float | None = None


@dataclass
class ExtractedContent:
    file_type: str                 # pdf | image | spreadsheet
    pages: list[PageContent] = field(default_factory=list)
    # Spreadsheets also keep structured rows: {sheet_name: [row_dict, ...]}
    tables: dict[str, list[dict]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.text.strip())
