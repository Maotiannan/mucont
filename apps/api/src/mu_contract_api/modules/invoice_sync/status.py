"""Small, batched status projection for the existing invoice directory."""
from sqlalchemy import func, select

from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication

ERRORS = {
    "invalid_identity": "生成时缺少稳定客户绑定，请核对客户后重新生成",
    "invalid_customer_binding": "生成时客户绑定不完整，请核对客户后重新生成",
    "invalid_amount": "生成金额超出可交付范围，请核对后重新生成",
    "unverified_generation_input": "整票文件输入尚不能核实，请重新生成整票",
    "http_401": "交付凭证无效，等待维护处理",
    "http_403": "交付权限不足，等待维护处理",
    "http_409": "账务关联冲突，等待维护核对",
    "http_422": "账务资料未通过接收校验，等待维护核对",
    "invalid_receipt": "尚未收到有效接收回执，将自动重试",
    "delivery_unavailable": "账务服务暂不可达，将自动重试",
}


def delivery_error_message(code):
    if not code:
        return None
    http_code, _, business_code = code.partition(":")
    message = ERRORS.get(http_code, "交付未完成，等待重试或维护核对")
    return f"{message}（{business_code}）" if business_code else message


def delivery_states(session, batch_ids):
    if not batch_ids:
        return {}
    ranked = select(Publication.invoice_batch_id, Publication.generation_id, Publication.delivery_state,
        Publication.last_error_code, Publication.attempts, Publication.next_attempt_at,
        func.row_number().over(partition_by=Publication.invoice_batch_id,
            order_by=(Publication.created_at.desc(), Publication.generation_id.desc())).label("rank")
        ).where(Publication.invoice_batch_id.in_(batch_ids)).subquery()
    return {row.invoice_batch_id: {
        "generation_id": row.generation_id, "state": row.delivery_state, "attempts": row.attempts,
        "error_code": row.last_error_code,
        "message": delivery_error_message(row.last_error_code),
        "next_attempt_at": row.next_attempt_at.isoformat() if row.next_attempt_at else None,
    } for row in session.execute(select(ranked).where(ranked.c.rank == 1))}
