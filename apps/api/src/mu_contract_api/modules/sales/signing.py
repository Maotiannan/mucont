from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.file_storage.repository import (
    FileUploadStateConflict,
    claim_confirmed_upload_version,
)
from mu_contract_api.modules.file_storage.schemas import FileOwner
from mu_contract_api.modules.platform.permissions import (
    DocumentExecutionPermissionError,
    ExecutionActor,
    require_customer_contract_sign_permission,
)
from mu_contract_api.modules.sales.models import Contract, ContractFile, ContractSignature
from mu_contract_api.modules.sales.schemas import (
    ContractStatus,
    CustomerContract,
    SignatureEvidence,
    SignatureMethod,
)
from mu_contract_api.modules.sales.workflow import SalesWorkflowError, record_contract_signature

CUSTOMER_CONTRACT_FILE_KIND = "customer_contract"


class ContractSigningNotFoundError(LookupError):
    pass


class ContractSigningConflictError(ValueError):
    pass


class PersistedContractSignature(BaseModel):
    id: str
    contract_id: str
    method: str
    signer_name: str
    account_id: str | None
    ip_address: str
    user_agent: str
    original_contract_hash: str
    signed_file_hash: str
    signed_at: str


class PersistedContractSigningResult(BaseModel):
    contract: CustomerContract
    signature: PersistedContractSignature


def execute_customer_contract_signing(
    *,
    contract_id: str,
    evidence: SignatureEvidence,
    session_factory: sessionmaker[Session],
    actor: ExecutionActor,
    requested_by_account_id: str,
    signature_id: str | None = None,
) -> PersistedContractSigningResult:
    with session_scope(session_factory) as session:
        record = session.get(Contract, contract_id)
        if record is None:
            raise ContractSigningNotFoundError(f"Contract {contract_id} was not found")

        require_customer_contract_sign_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            target_customer_id=record.customer_id,
            object_type="contract",
            object_id=record.id,
        )
        if evidence.account_id != actor.account_id:
            raise DocumentExecutionPermissionError(
                "signature account_id must match the authenticated actor account id"
            )

        if record.status == ContractStatus.CUSTOMER_SIGNED.value:
            raise ContractSigningConflictError(f"Contract {contract_id} is already signed")

        sent_file = _latest_customer_contract_file(session, contract_id)
        if sent_file is None:
            raise SalesWorkflowError("Contract requires a sent customer contract file before signing")

        if evidence.method == SignatureMethod.UPLOAD:
            if not evidence.signed_file_version_id:
                raise FileUploadStateConflict(
                    "uploaded signatures require signed_file_version_id"
                )
            claimed = claim_confirmed_upload_version(
                session,
                version_id=evidence.signed_file_version_id or "",
                actor_account_id=requested_by_account_id,
                upload_kind="signed_contract",
                owner=FileOwner(
                    object_type="contract",
                    object_id=record.id,
                    role="signed_contract",
                ),
            )
            if claimed.version.sha256 != evidence.signed_file_hash:
                raise FileUploadStateConflict(
                    "signed_file_hash does not match the confirmed uploaded version"
                )

        contract = _contract_from_record(record, contract_file_hash=sent_file.file_hash)
        signed_contract = record_contract_signature(contract, evidence)
        signature = _signature_result(
            signature_id=signature_id or str(uuid4()),
            contract_id=contract_id,
            evidence=evidence,
        )

        record.status = signed_contract.status.value
        record.snapshot = _signed_snapshot(record.snapshot, evidence)
        session.add(_signature_record(signature))

        return PersistedContractSigningResult(contract=signed_contract, signature=signature)


def _latest_customer_contract_file(session: Session, contract_id: str) -> ContractFile | None:
    return session.scalars(
        select(ContractFile)
        .where(
            ContractFile.contract_id == contract_id,
            ContractFile.file_kind == CUSTOMER_CONTRACT_FILE_KIND,
        )
        .order_by(ContractFile.version_number.desc(), ContractFile.created_at.desc())
        .limit(1)
    ).first()


def _contract_from_record(record: Contract, *, contract_file_hash: str) -> CustomerContract:
    return CustomerContract(
        id=record.id,
        customer_id=record.customer_id,
        quote_version_id=record.quote_version_id,
        status=ContractStatus(record.status),
        delivery_date=record.delivery_date,
        payment_terms=record.payment_terms,
        trade_terms=record.trade_terms,
        port=record.port,
        remarks=record.remarks,
        contract_file_hash=contract_file_hash,
        snapshot=record.snapshot,
    )


def _signature_result(
    *,
    signature_id: str,
    contract_id: str,
    evidence: SignatureEvidence,
) -> PersistedContractSignature:
    return PersistedContractSignature(
        id=signature_id,
        contract_id=contract_id,
        method=evidence.method.value,
        signer_name=evidence.signer_name,
        account_id=evidence.account_id,
        ip_address=evidence.ip_address,
        user_agent=evidence.user_agent,
        original_contract_hash=evidence.original_contract_hash,
        signed_file_hash=evidence.signed_file_hash,
        signed_at=evidence.signed_at,
    )


def _signature_record(signature: PersistedContractSignature) -> ContractSignature:
    return ContractSignature(
        id=signature.id,
        contract_id=signature.contract_id,
        method=signature.method,
        signer_name=signature.signer_name,
        account_id=signature.account_id,
        ip_address=signature.ip_address,
        user_agent=signature.user_agent,
        original_contract_hash=signature.original_contract_hash,
        signed_file_hash=signature.signed_file_hash,
        signed_at=signature.signed_at,
    )


def _signed_snapshot(snapshot: dict, evidence: SignatureEvidence) -> dict:
    return {
        **(snapshot or {}),
        "signature_evidence": evidence.model_dump(mode="json"),
    }
