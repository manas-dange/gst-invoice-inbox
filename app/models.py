"""Pydantic schemas for structured invoice extraction and validation."""

from pydantic import BaseModel, Field


class ExtractedLineItem(BaseModel):
    description: str = Field(default="", description="Item or service description")
    hsn_sac: str = Field(default="", description="HSN or SAC code")
    quantity: float = Field(default=1.0, ge=0.0)
    rate: float = Field(default=0.0, ge=0.0)
    taxable_value: float = Field(default=0.0, ge=0.0)
    tax_rate: float = Field(default=0.0, ge=0.0)
    cgst: float = Field(default=0.0, ge=0.0)
    sgst: float = Field(default=0.0, ge=0.0)
    igst: float = Field(default=0.0, ge=0.0)
    total: float = Field(default=0.0, ge=0.0)


class ExtractedInvoice(BaseModel):
    supplier_name: str = Field(default="")
    supplier_gstin: str = Field(default="")
    recipient_gstin: str = Field(default="")
    invoice_number: str = Field(default="")
    invoice_date: str = Field(default="", description="YYYY-MM-DD")
    place_of_supply: str = Field(default="", description="2-digit state code e.g. 27")
    taxable_value: float = Field(default=0.0, ge=0.0)
    cgst_amount: float = Field(default=0.0, ge=0.0)
    sgst_amount: float = Field(default=0.0, ge=0.0)
    igst_amount: float = Field(default=0.0, ge=0.0)
    total_amount: float = Field(default=0.0, ge=0.0)
    is_reverse_charge: bool = Field(default=False)
    line_items: list[ExtractedLineItem] = Field(default_factory=list)
    extraction_source: str = Field(default="regex")
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
