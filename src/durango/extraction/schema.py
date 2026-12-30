"""The shape Claude must answer in (structured outputs).

The SDK turns these Pydantic models into a JSON Schema and the API constrains the
reply to it, so we get validated objects instead of parsing free text.
Keep to the JSON Schema subset structured outputs accepts: plain types, lists,
nested objects. No `nullable` keyword (the API rejects it with a 400), so "no table"
is an empty table plus `has_table: false` rather than a null.
"""

from pydantic import BaseModel, Field


class CellRef(BaseModel):
    """A cell by 0-based position: `row` indexes `rows`, `column` indexes `columns`."""

    row: int
    column: int


class ExtractedTable(BaseModel):
    columns: list[str] = Field(
        description="Column headers exactly as written. Empty if there is no table."
    )
    rows: list[list[str]] = Field(
        description=(
            "One list of cell strings per row, in column order, transcribed exactly "
            'as written. Use "" for a blank or unreadable cell; never guess a value.'
        )
    )
    uncertain_cells: list[CellRef] = Field(
        description="Cells that are hard to read or ambiguous, for a person to check."
    )


class ImageExtraction(BaseModel):
    description: str = Field(
        description="One or two plain sentences on what the image shows."
    )
    tags: list[str] = Field(
        description=(
            'Short lowercase labels for what is visible, e.g. "damaged building", '
            '"flooded road", "handwritten form". At most 8.'
        )
    )
    has_table: bool = Field(
        description="True only if the image contains tabular data (rows and columns)."
    )
    table: ExtractedTable
