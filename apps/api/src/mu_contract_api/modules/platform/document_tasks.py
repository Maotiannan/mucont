"""统一文档生成任务的纯状态模型。

该模块只描述任务契约，不负责数据库、队列、文件内容或 renderer。
现有 DocumentJob、发票批次文件槽和 StorageSyncJobRecord 可以逐步映射到这里。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Literal


TaskStatus = Literal[
    "queued",
    "running",
    "partial_success",
    "succeeded",
    "failed",
    "cancelled",
    "needs_regeneration",
]
TaskFileStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]

TASK_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "running",
        "partial_success",
        "succeeded",
        "failed",
        "cancelled",
        "needs_regeneration",
    }
)

TASK_FILE_STATUSES: frozenset[str] = frozenset(
    {"queued", "running", "succeeded", "failed", "cancelled"}
)

_TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelled", "needs_regeneration"}),
    "running": frozenset(
        {"partial_success", "succeeded", "failed", "cancelled", "needs_regeneration"}
    ),
    "partial_success": frozenset({"running", "needs_regeneration"}),
    "succeeded": frozenset({"needs_regeneration", "running"}),
    "failed": frozenset({"queued", "running", "needs_regeneration"}),
    "cancelled": frozenset({"queued", "running"}),
    "needs_regeneration": frozenset({"queued", "running", "cancelled"}),
}


@dataclass(frozen=True)
class DocumentTaskFile:
    """一个生成文件的可观察结果，不包含文件二进制内容。"""

    file_id: str
    output_kind: str
    file_name: str
    status: TaskFileStatus = "queued"
    version_id: str | None = None
    storage_object_id: str | None = None
    error_code: str | None = None
    error_summary: str | None = None
    retryable: bool = False
    downloadable: bool = False
    storage_sync_summary: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in TASK_FILE_STATUSES:
            raise ValueError(f"未知文件任务状态: {self.status}")
        if self.status == "succeeded" and not self.version_id:
            raise ValueError("成功文件必须具备 version_id")
        if self.downloadable and self.status != "succeeded":
            raise ValueError("非成功文件不能标记为可下载")


@dataclass(frozen=True)
class DocumentTaskSummary:
    """任务中心需要的稳定摘要。"""

    task_id: str
    task_type: str
    object_type: str
    object_id: str
    input_version: str | None
    idempotency_key: str
    status: TaskStatus = "queued"
    execution_mode: Literal["inline", "background"] = "inline"
    current_phase: str | None = None
    files: tuple[DocumentTaskFile, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in TASK_STATUSES:
            raise ValueError(f"未知文档任务状态: {self.status}")
        if not self.idempotency_key.strip():
            raise ValueError("文档任务必须具备幂等键")
        if len({file.file_id for file in self.files}) != len(self.files):
            raise ValueError("同一任务内文件 ID 不能重复")

    @property
    def total_files(self) -> int:
        return len(self.files)

    @property
    def succeeded_files(self) -> int:
        return sum(file.status == "succeeded" for file in self.files)

    @property
    def failed_files(self) -> int:
        return sum(file.status == "failed" for file in self.files)

    @property
    def completed_files(self) -> int:
        return sum(file.status in {"succeeded", "failed", "cancelled"} for file in self.files)

    def to_dict(self) -> dict[str, object]:
        return {
            **asdict(self),
            "files": [asdict(file) for file in self.files],
            "total_files": self.total_files,
            "completed_files": self.completed_files,
            "succeeded_files": self.succeeded_files,
            "failed_files": self.failed_files,
        }

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "DocumentTaskSummary":
        files = tuple(DocumentTaskFile(**file) for file in value.get("files", []))
        return cls(
            task_id=value["task_id"], task_type=value["task_type"],
            object_type=value["object_type"], object_id=value["object_id"],
            input_version=value.get("input_version"),
            idempotency_key=value["idempotency_key"], status=value["status"],
            execution_mode=value.get("execution_mode", "inline"),
            current_phase=value.get("current_phase"), files=files,
        )

    def with_file(self, result: DocumentTaskFile) -> "DocumentTaskSummary":
        if result.file_id not in {file.file_id for file in self.files}:
            raise ValueError("文件不属于本次生成任务")
        files = tuple(result if file.file_id == result.file_id else file for file in self.files)
        status = derive_task_status(files)
        if status != "running" and any(file.error_code == "superseded" for file in files):
            status = "needs_regeneration"
        return replace(self, files=files, status=status,
                       current_phase="rendering" if status == "running" else "completed")

    def transition(self, status: TaskStatus, *, current_phase: str | None = None) -> "DocumentTaskSummary":
        if status not in TASK_STATUSES:
            raise ValueError(f"未知文档任务状态: {status}")
        if status != self.status and status not in _TASK_TRANSITIONS[self.status]:
            raise ValueError(f"文档任务不能从 {self.status} 转为 {status}")
        return DocumentTaskSummary(
            task_id=self.task_id,
            task_type=self.task_type,
            object_type=self.object_type,
            object_id=self.object_id,
            input_version=self.input_version,
            idempotency_key=self.idempotency_key,
            status=status,
            execution_mode=self.execution_mode,
            current_phase=current_phase if current_phase is not None else self.current_phase,
            files=self.files,
        )


def derive_task_status(files: tuple[DocumentTaskFile, ...], *, cancelled: bool = False) -> TaskStatus:
    """根据文件终态得到任务终态；空文件集合必须由调用方继续保持 queued/running。"""

    if cancelled and any(file.status == "cancelled" for file in files):
        return "cancelled"
    if not files or any(file.status in {"queued", "running"} for file in files):
        return "running"
    succeeded = sum(file.status == "succeeded" for file in files)
    failed = sum(file.status == "failed" for file in files)
    cancelled_count = sum(file.status == "cancelled" for file in files)
    if succeeded and (failed or cancelled_count):
        return "partial_success"
    if succeeded == len(files):
        return "succeeded"
    if cancelled_count == len(files):
        return "cancelled"
    return "failed"
