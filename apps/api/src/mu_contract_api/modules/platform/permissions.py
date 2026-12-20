from pydantic import BaseModel, Field

from mu_contract_api.modules.accounts.models import AccountKind, InternalRole

DOCUMENT_EXECUTE_PERMISSION = "document.execute"
CONTRACT_SIGN_PERMISSION = "contract.sign"
DETAILS_MATERIALIZE_PERMISSION = "shipment.details.materialize"
SHIPMENT_ALLOCATE_PERMISSION = "shipment.allocation.execute"
CUSTOMER_FREIGHT_ALLOCATE_PERMISSION = "shipment.customer_freight.allocate"
SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION = "shipment.official_export.read"
SHIPMENT_OFFICIAL_EXPORT_EXECUTE_PERMISSION = "shipment.official_export.execute"
INVOICE_SET_CREATE_PERMISSION = "invoice.set.create"
PACKING_DETAIL_REPLACE_PERMISSION = "invoice.packing_detail.replace"
SUPPLIER_ATTACHMENT_EXECUTE_PERMISSION = "contract.supplier_attachment.execute"
INVOICE_WORKBOOK_EXECUTE_PERMISSION = "invoice.workbook.execute"
PRODUCT_TEMPLATE_DOCUMENT_EXECUTE_PERMISSION = "product.template_document.execute"

_ADMIN_ROLES = {InternalRole.ROOT_ADMIN, InternalRole.BRANCH_ADMIN}
_PERMISSION_IMPLICATIONS = {
    SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION: {SHIPMENT_OFFICIAL_EXPORT_EXECUTE_PERMISSION},
}


class DocumentExecutionPermissionError(PermissionError):
    pass


class ExecutionActor(BaseModel):
    account_id: str
    account_kind: AccountKind
    internal_role: InternalRole | None = None
    customer_id: str | None = None
    permissions: list[str] = Field(default_factory=list)
    staff_authorized: bool = Field(default=False, exclude=True)


def require_document_execution_permission(
    *,
    actor: ExecutionActor,
    requested_by_account_id: str,
    action: str,
    target_customer_id: str | None,
    object_type: str,
    object_id: str,
) -> None:
    if actor.account_id != requested_by_account_id:
        raise DocumentExecutionPermissionError(
            "requested_by_account_id must match the authenticated actor account id"
        )

    if actor.account_kind == AccountKind.CUSTOMER:
        raise DocumentExecutionPermissionError(
            "Customer accounts cannot execute persisted document generation"
        )

    if actor.customer_id is not None and target_customer_id != actor.customer_id:
        raise DocumentExecutionPermissionError(
            f"Actor is not scoped to {object_type} {object_id}'s target customer"
        )

    if actor.staff_authorized:
        feature = {
            "purchase_order.create": "contract.write",
            DETAILS_MATERIALIZE_PERMISSION:"shipment.write",
            SHIPMENT_ALLOCATE_PERMISSION:"shipment.write",
            CUSTOMER_FREIGHT_ALLOCATE_PERMISSION:"invoice.write",
            SHIPMENT_OFFICIAL_EXPORT_READ_PERMISSION:"shipment.read",
            SHIPMENT_OFFICIAL_EXPORT_EXECUTE_PERMISSION:"shipment.issue",
            INVOICE_SET_CREATE_PERMISSION:"invoice.write",
            PACKING_DETAIL_REPLACE_PERMISSION:"packing.write",
            SUPPLIER_ATTACHMENT_EXECUTE_PERMISSION:"contract.issue",
            INVOICE_WORKBOOK_EXECUTE_PERMISSION:"invoice.issue",
            PRODUCT_TEMPLATE_DOCUMENT_EXECUTE_PERMISSION:"product.issue",
        }.get(action)
        if feature and feature in actor.permissions:
            return
        raise DocumentExecutionPermissionError("当前账号未获该操作授权")
    if actor.account_kind == AccountKind.INTERNAL and actor.internal_role in _ADMIN_ROLES:
        return

    if _has_permission(actor, action):
        return

    raise DocumentExecutionPermissionError(
        f"Actor {actor.account_id} does not have permission {action}"
    )


def require_customer_contract_sign_permission(
    *,
    actor: ExecutionActor,
    requested_by_account_id: str,
    target_customer_id: str,
    object_type: str,
    object_id: str,
) -> None:
    if actor.account_id != requested_by_account_id:
        raise DocumentExecutionPermissionError(
            "requested_by_account_id must match the authenticated actor account id"
        )

    if actor.account_kind != AccountKind.CUSTOMER:
        raise DocumentExecutionPermissionError(
            "Only customer accounts can sign customer contracts through this endpoint"
        )

    if actor.customer_id != target_customer_id:
        raise DocumentExecutionPermissionError(
            f"Actor is not scoped to {object_type} {object_id}'s target customer"
        )

    if _has_permission(actor, CONTRACT_SIGN_PERMISSION):
        return

    raise DocumentExecutionPermissionError(
        f"Actor {actor.account_id} does not have permission {CONTRACT_SIGN_PERMISSION}"
    )


def _has_permission(actor: ExecutionActor, action: str) -> bool:
    permissions = set(actor.permissions)
    implied = _PERMISSION_IMPLICATIONS.get(action, set())
    return (
        action in permissions
        or DOCUMENT_EXECUTE_PERMISSION in permissions
        or bool(permissions.intersection(implied))
    )
