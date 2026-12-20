from typing import Any

from pydantic import BaseModel, Field


class ReferenceCaseFile(BaseModel):
    root_name: str
    relative_path: str
    file_name: str
    extension: str
    size_bytes: int
    workflow: str


class ReferenceCaseRootSummary(BaseModel):
    root_name: str
    relative_path: str
    exists: bool
    file_count: int = 0
    total_size_bytes: int = 0
    extension_counts: dict[str, int] = Field(default_factory=dict)
    workflow_counts: dict[str, int] = Field(default_factory=dict)


class ReferenceCaseCatalog(BaseModel):
    configured_roots: list[str]
    roots: list[ReferenceCaseRootSummary]
    missing_roots: list[str]
    total_files: int
    total_size_bytes: int
    extension_counts: dict[str, int]
    workflow_counts: dict[str, int]
    files: list[ReferenceCaseFile] = Field(default_factory=list)
    files_truncated: bool = False


class ReferenceCaseFormatFile(BaseModel):
    root_name: str
    relative_path: str
    file_name: str
    extension: str
    workflow: str
    size_bytes: int
    format_family: str
    inspection_status: str
    layout_signature: str
    observations: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class ReferenceCasePathSignature(BaseModel):
    relative_path: str
    exists: bool
    configured: bool
    root_name: str | None = None
    file_name: str | None = None
    extension: str | None = None
    workflow: str | None = None
    size_bytes: int | None = None
    format_family: str | None = None
    inspection_status: str | None = None
    layout_signature: str | None = None
    error: str | None = None


class ReferenceCaseFormatPattern(BaseModel):
    format_family: str
    layout_signature: str
    file_count: int
    examples: list[str] = Field(default_factory=list)
    workflow_counts: dict[str, int] = Field(default_factory=dict)


class ReferenceCaseFormatAudit(BaseModel):
    configured_roots: list[str]
    missing_roots: list[str]
    total_files: int
    inspected_files: int
    limited_files: int
    failed_files: int
    family_counts: dict[str, int]
    status_counts: dict[str, int]
    workflow_counts: dict[str, int]
    patterns: list[ReferenceCaseFormatPattern]
    files: list[ReferenceCaseFormatFile] = Field(default_factory=list)
    files_truncated: bool = False


class ReferenceCaseReviewIssue(BaseModel):
    relative_path: str
    root_name: str
    file_name: str
    workflow: str
    format_family: str
    inspection_status: str
    layout_signature: str
    error: str | None = None


class ReferenceCaseReleaseReview(BaseModel):
    gate_id: str
    workflow_id: str
    required_checkpoint_ids: list[str]
    manual_review_required: bool
    release_status: str
    review_instructions_cn: str
    blocking_reasons: list[str] = Field(default_factory=list)
    configured_roots: list[str]
    missing_roots: list[str]
    catalog_total_files: int
    format_audit_total_files: int
    inspected_files: int
    limited_files: int
    failed_files: int
    root_file_counts: dict[str, int]
    workflow_counts: dict[str, int]
    family_counts: dict[str, int]
    status_counts: dict[str, int]
    limited_file_samples: list[ReferenceCaseReviewIssue] = Field(default_factory=list)
    failed_file_samples: list[ReferenceCaseReviewIssue] = Field(default_factory=list)
    files_truncated: bool = False
