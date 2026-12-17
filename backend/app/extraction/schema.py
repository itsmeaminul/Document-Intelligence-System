from decimal import Decimal

from pydantic import BaseModel, Field

CORE_FIELDS = [
    "invoice_number", "invoice_date", "supplier_name", "customer_name",
    "subtotal", "tax", "total", "currency",
]


class LineItem(BaseModel):
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class Invoice(BaseModel):
    """Structured invoice. Every field is optional: None means 'not found / uncertain'."""

    invoice_number: str | None = None
    invoice_date: str | None = None            # ISO 8601 (YYYY-MM-DD)
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    currency: str | None = None                # ISO 4217
    line_items: list[LineItem] = Field(default_factory=list)

    # provenance, filled by the extractor (not by the LLM)
    confidences: dict[str, float] = Field(default_factory=dict)
    sources: dict[str, str] = Field(default_factory=dict)       # field -> rules | llm | spreadsheet
    notes: list[str] = Field(default_factory=list)
    source_pages: list[int] = Field(default_factory=list)
    llm_failed: bool = False                   # the LLM was needed but unavailable (rate limit, outage)


# JSON schema the LLM must follow (subset of Invoice, no provenance).
LLM_SCHEMA = {
    "type": "object",
    "properties": {
        "invoice_number": {"type": "string", "nullable": True},
        "invoice_date": {"type": "string", "nullable": True},
        "supplier_name": {"type": "string", "nullable": True},
        "customer_name": {"type": "string", "nullable": True},
        "subtotal": {"type": "number", "nullable": True},
        "tax": {"type": "number", "nullable": True},
        "total": {"type": "number", "nullable": True},
        "currency": {"type": "string", "nullable": True},
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string", "nullable": True},
                    "quantity": {"type": "number", "nullable": True},
                    "unit_price": {"type": "number", "nullable": True},
                    "amount": {"type": "number", "nullable": True},
                },
            },
        },
    },
    "required": ["invoice_number", "invoice_date", "supplier_name", "customer_name",
                 "subtotal", "tax", "total", "currency", "line_items"],
}
