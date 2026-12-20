from pydantic import BaseModel, Field


class MarkGenerateRequest(BaseModel):
    mark_text: str = Field(min_length=1, max_length=80)
    kind: str = Field(default="main", min_length=1, max_length=32)


class MarkImageOutput(BaseModel):
    mark_text: str
    kind: str
    file_name: str
    storage_path: str
    file_size: int
    file_hash: str
    mime_type: str = "image/png"
    asset_url: str
