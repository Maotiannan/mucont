import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";

export type ShipmentEndpointKind =
  | "details-materialize"
  | "details-materialize-execute"
  | "allocation-calculate"
  | "allocation-calculate-execute"
  | "invoice-preview"
  | "invoice-execute"
  | "official-gate"
  | "worklist-list"
  | "worklist-row-update"
  | "worklist-row-duplicate";

export type CustomerContract = {
  id: string;
  customer_id: string;
  quote_version_id: string;
  status: string;
  delivery_date: string;
  payment_terms: string;
  trade_terms: string;
  port: string;
  remarks?: string | null;
  contract_file_hash?: string | null;
  signature_evidence?: Record<string, unknown> | null;
  snapshot: Record<string, unknown>;
};

export type ContractItemForDetailInput = {
  id: string;
  contract_id: string;
  product_id: string | null;
  item_no: string;
  quantity: string | number;
  unit: string;
  unit_price: string | number;
  currency: string;
  snapshot?: Record<string, unknown>;
};

export type DetailRow = {
  id: string;
  contract_id: string;
  customer_id: string;
  product_id: string | null;
  item_no: string;
  planned_quantity: string | number;
  unit: string;
  planned_cartons?: string | number | null;
  status?: string;
  snapshot?: Record<string, unknown>;
};

export type PackingScheme = {
  id: string;
  product_id: string | null;
  customer_id?: string | null;
  supplier_id?: string | null;
  name: string;
  is_product_default?: boolean;
  conversion_value: string | number;
  carton_unit: string;
  carton_length: string | number;
  carton_width: string | number;
  carton_height: string | number;
  carton_volume: string | number;
  carton_gross_weight: string | number;
  carton_net_weight: string | number;
};

export type ShipmentAllocationInput = {
  detail: DetailRow;
  packing_scheme: PackingScheme;
  actual_quantity?: string | number | null;
  actual_cartons?: string | number | null;
  final_quantity_override?: string | number | null;
  final_cartons_override?: string | number | null;
  gross_weight_override?: string | number | null;
  net_weight_override?: string | number | null;
  cbm_override?: string | number | null;
  remarks?: string | null;
};

export type ShipmentAllocation = {
  detail_id: string;
  contract_id: string;
  customer_id: string;
  product_id: string | null;
  item_no: string;
  packing_scheme_id: string;
  actual_quantity: string | number;
  actual_cartons: string | number;
  unit: string;
  carton_unit: string;
  gross_weight: string | number;
  net_weight: string | number;
  cbm: string | number;
  remarks?: string | null;
  used_overrides: boolean;
};

export type InvoiceHeader = {
  invoice_date: string;
  currency: string;
  trade_terms: string;
  port: string;
  route?: string | null;
  container_no?: string | null;
};

export type InvoicePreviewPayload = {
  invoice_number: string;
  contract_id: string;
  customer_id: string;
  header: InvoiceHeader;
  allocations: ShipmentAllocation[];
  unit_prices_by_item_no: Record<string, string | number>;
};

export type InvoiceSetSnapshot = {
  invoice_number: string;
  contract_id: string;
  customer_id: string;
  header: InvoiceHeader;
  invoice_lines: Array<Record<string, unknown>>;
  packing_list_lines: Array<Record<string, unknown>>;
  invoice_total: string | number;
  packing_detail_file?: Record<string, unknown> | null;
};

export type CustomerAllocationInput = {
  customer_id: string;
  contract_ids: string[];
  package_count?: string | number | null;
  cbm?: string | number | null;
  space?: string | number | null;
  freight_allocation?: string | number | null;
  confirmed?: boolean;
  remarks?: string | null;
};

export type DetailsPreviewPayload = {
  contract: CustomerContract;
  items: ContractItemForDetailInput[];
  detail_ids_by_contract_item_id: Record<string, string>;
};

export type OfficialGatePreviewPayload = {
  rows: CustomerAllocationInput[];
};

export type OfficialGatePreview = {
  can_generate_official_exports: boolean;
};

export type ShipmentWorklistStatus = "生产中" | "完成" | "进仓" | "返工";

export type ShipmentWorklistRow = {
  row_id: string;
  source_attachment_batch_id: string;
  source_attachment_batch_name?: string | null;
  source_attachment_file_id?: string | null;
  purchase_order_id: string;
  order_no: string;
  factory: string;
  product_category: string;
  product_name?: string | null;
  source_product_deleted: boolean;
  source_product_deleted_message?: string | null;
  estimated_packages: string;
  estimated_volume: string;
  estimated_gross_weight: string;
  estimated_net_weight: string;
  shipment_quantity: string;
  unit: string;
  actual_packages?: string | null;
  actual_volume?: string | null;
  status: ShipmentWorklistStatus;
  packing_list?: string | null;
  remarks?: string | null;
  created_at: string;
  updated_at: string;
  snapshot: Record<string, unknown>;
};

export type ShipmentWorklistListPayload = {
  purchase_order_id?: string | null;
  source_attachment_batch_id?: string | null;
  status?: ShipmentWorklistStatus | null;
};

export type ShipmentWorklistListResult = {
  rows: ShipmentWorklistRow[];
};

export type ShipmentWorklistRowUpdatePayload = {
  row_id: string;
  order_no?: string | null;
  factory?: string | null;
  product_category?: string | null;
  product_name?: string | null;
  estimated_packages?: string | number | null;
  estimated_volume?: string | number | null;
  estimated_gross_weight?: string | number | null;
  estimated_net_weight?: string | number | null;
  shipment_quantity?: string | number | null;
  unit?: string | null;
  actual_packages?: string | number | null;
  actual_volume?: string | number | null;
  status?: ShipmentWorklistStatus | null;
  packing_list?: string | null;
  remarks?: string | null;
};

export type ShipmentWorklistRowDuplicatePayload = {
  row_id: string;
  new_row_id?: string | null;
  remarks?: string | null;
};

export type ShipmentActor = {
  account_id: string;
  account_kind: "internal" | "service" | "customer";
  internal_role?: string | null;
  customer_id?: string | null;
  permissions: string[];
};

export type DetailsMaterializeExecuteRequest = {
  contract_id: string;
  actor: ShipmentActor;
  requested_by_account_id: string;
  now: string;
  manual_review_evidence_id: string;
  detail_ids_by_contract_item_id: Record<string, string>;
  audit_record_id?: string | null;
};

export type ShipmentAllocationExecuteRequest = {
  detail_id: string;
  packing_scheme_id: string;
  shipment_id: string;
  shipment_no: string;
  container_no?: string | null;
  shipped_at?: string | null;
  actual_quantity?: string | number | null;
  actual_cartons?: string | number | null;
  final_quantity_override?: string | number | null;
  final_cartons_override?: string | number | null;
  gross_weight_override?: string | number | null;
  net_weight_override?: string | number | null;
  cbm_override?: string | number | null;
  remarks?: string | null;
  actor: ShipmentActor;
  requested_by_account_id: string;
  now: string;
  manual_review_evidence_id: string;
  allocation_id?: string | null;
  audit_record_id?: string | null;
};

export type InvoiceExecuteRequest = {
  invoice_set_id: string;
  invoice_number: string;
  shipment_id: string;
  contract_id: string;
  customer_id: string;
  header: InvoiceHeader;
  actor: ShipmentActor;
  requested_by_account_id: string;
  now: string;
  manual_review_evidence_id: string;
  invoice_line_ids_by_item_no: Record<string, string>;
  packing_list_line_ids_by_item_no: Record<string, string>;
  audit_record_id?: string | null;
};

export type DetailMaterializationResult = {
  contract_id: string;
  created_count: number;
  existing_count: number;
  details: DetailRow[];
  audit_record_id: string | null;
  audit_event: Record<string, unknown> | null;
};

export type PersistedShipmentAllocationResult = {
  shipment_id: string;
  allocation_id: string;
  allocation: ShipmentAllocation;
  audit_record_id: string;
  audit_event: Record<string, unknown>;
};

export type PersistedInvoiceSetResult = {
  invoice_set_id: string;
  invoice_number: string;
  invoice_line_count: number;
  packing_list_line_count: number;
  snapshot: InvoiceSetSnapshot;
  audit_record_id: string;
  audit_event: Record<string, unknown>;
};

export type FetchShipmentInput<TPayload> = {
  apiBaseUrl?: string | null;
  payload: TPayload;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
};

export class ShipmentApiError extends Error {
  readonly status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "ShipmentApiError";
    this.status = status;
  }
}

export function shipmentEndpoint(apiBaseUrl: string | null | undefined, kind: ShipmentEndpointKind): string {
  const baseUrl = resolveShipmentApiBaseUrl(apiBaseUrl);
  const paths: Record<ShipmentEndpointKind, string> = {
    "details-materialize": "/shipments/details/materialize/preview",
    "details-materialize-execute": "/shipments/details/materialize/execute",
    "allocation-calculate": "/shipments/allocations/calculate/preview",
    "allocation-calculate-execute": "/shipments/allocations/calculate/execute",
    "invoice-preview": "/shipments/invoices/preview",
    "invoice-execute": "/shipments/invoices/execute",
    "official-gate": "/shipments/multi-customer/official-gate/preview",
    "worklist-list": "/shipments/worklist/list",
    "worklist-row-update": "/shipments/worklist/rows/update",
    "worklist-row-duplicate": "/shipments/worklist/rows/duplicate",
  };
  return `${baseUrl}${paths[kind]}`;
}

export function resolveShipmentApiBaseUrl(value?: string | null): string {
  return resolveApiBaseUrl(value);
}

export function buildDetailsPreviewPayloadFromJson(input: {
  contractJson: string;
  contractItemsJson: string;
  detailIdsJson: string;
}): DetailsPreviewPayload {
  return {
    contract: ensureRecord(parseJson(input.contractJson || "{}"), "contract JSON") as CustomerContract,
    items: parseJsonArray(input.contractItemsJson, "contract items JSON").map(
      (item) => ensureRecord(item, "contract item entries") as ContractItemForDetailInput,
    ),
    detail_ids_by_contract_item_id: ensureStringRecord(
      parseJson(input.detailIdsJson || "{}"),
      "detail IDs JSON",
    ),
  };
}

export function shipmentExecutionReady(hasPreview: boolean, manualConfirmed: boolean, isLoading: boolean): boolean {
  return hasPreview && manualConfirmed && !isLoading;
}

export function parseShipmentActorJson(value: string): ShipmentActor {
  const actor = ensureRecord(parseJson(value || "{}"), "actor JSON");
  const permissions = actor.permissions;
  if (!Array.isArray(permissions) || !permissions.every((permission) => typeof permission === "string")) {
    throw new ShipmentApiError("permissions must be an array of strings");
  }
  return actor as ShipmentActor;
}

export function buildDetailsMaterializeExecutePayloadFromJson(input: {
  contractJson: string;
  actorJson: string;
  requestedByAccountId: string;
  now: string;
  detailIdsJson: string;
  manualReviewEvidenceId?: string | null;
  auditRecordId?: string | null;
  confirmed: boolean;
}): DetailsMaterializeExecuteRequest {
  if (!input.confirmed) {
    throw new ShipmentApiError("manual confirmation is required before persisted shipment execution");
  }
  const contract = ensureRecord(parseJson(input.contractJson || "{}"), "contract JSON") as CustomerContract;
  return {
    contract_id: requiredText(contract.id, "contract id"),
    actor: parseShipmentActorJson(input.actorJson),
    requested_by_account_id: requiredText(input.requestedByAccountId, "requested_by_account_id"),
    now: requiredText(input.now, "now"),
    manual_review_evidence_id: requiredText(input.manualReviewEvidenceId ?? "", "manual review evidence id"),
    detail_ids_by_contract_item_id: ensureStringRecord(parseJson(input.detailIdsJson || "{}"), "detail IDs JSON"),
    audit_record_id: optionalText(input.auditRecordId),
  };
}

export function buildAllocationExecutePayload(input: {
  detail: DetailRow;
  packingScheme: PackingScheme;
  shipmentId: string;
  shipmentNo: string;
  containerNo?: string | null;
  shippedAt?: string | null;
  actualQuantity?: string | number | null;
  actualCartons?: string | number | null;
  finalQuantityOverride?: string | number | null;
  finalCartonsOverride?: string | number | null;
  grossWeightOverride?: string | number | null;
  netWeightOverride?: string | number | null;
  cbmOverride?: string | number | null;
  remarks?: string | null;
  actorJson: string;
  requestedByAccountId: string;
  now: string;
  manualReviewEvidenceId?: string | null;
  allocationId?: string | null;
  auditRecordId?: string | null;
  confirmed: boolean;
}): ShipmentAllocationExecuteRequest {
  if (!input.confirmed) {
    throw new ShipmentApiError("manual confirmation is required before persisted shipment execution");
  }
  return {
    detail_id: input.detail.id,
    packing_scheme_id: input.packingScheme.id,
    shipment_id: requiredText(input.shipmentId, "shipment_id"),
    shipment_no: requiredText(input.shipmentNo, "shipment_no"),
    container_no: optionalText(input.containerNo),
    shipped_at: optionalText(input.shippedAt),
    actual_quantity: optionalNumberish(input.actualQuantity),
    actual_cartons: optionalNumberish(input.actualCartons),
    final_quantity_override: optionalNumberish(input.finalQuantityOverride),
    final_cartons_override: optionalNumberish(input.finalCartonsOverride),
    gross_weight_override: optionalNumberish(input.grossWeightOverride),
    net_weight_override: optionalNumberish(input.netWeightOverride),
    cbm_override: optionalNumberish(input.cbmOverride),
    remarks: optionalText(input.remarks),
    actor: parseShipmentActorJson(input.actorJson),
    requested_by_account_id: requiredText(input.requestedByAccountId, "requested_by_account_id"),
    now: requiredText(input.now, "now"),
    manual_review_evidence_id: requiredText(input.manualReviewEvidenceId ?? "", "manual review evidence id"),
    allocation_id: optionalText(input.allocationId),
    audit_record_id: optionalText(input.auditRecordId),
  };
}

export function buildInvoiceExecutePayload(input: {
  invoiceSetId: string;
  invoiceNumber: string;
  shipmentId: string;
  contractId: string;
  customerId: string;
  header: InvoiceHeader;
  actorJson: string;
  requestedByAccountId: string;
  now: string;
  invoiceLineIdsJson: string;
  packingListLineIdsJson: string;
  manualReviewEvidenceId?: string | null;
  auditRecordId?: string | null;
  confirmed: boolean;
}): InvoiceExecuteRequest {
  if (!input.confirmed) {
    throw new ShipmentApiError("manual confirmation is required before persisted shipment execution");
  }
  return {
    invoice_set_id: requiredText(input.invoiceSetId, "invoice_set_id"),
    invoice_number: requiredText(input.invoiceNumber, "invoice_number"),
    shipment_id: requiredText(input.shipmentId, "shipment_id"),
    contract_id: requiredText(input.contractId, "contract_id"),
    customer_id: requiredText(input.customerId, "customer_id"),
    header: input.header,
    actor: parseShipmentActorJson(input.actorJson),
    requested_by_account_id: requiredText(input.requestedByAccountId, "requested_by_account_id"),
    now: requiredText(input.now, "now"),
    manual_review_evidence_id: requiredText(input.manualReviewEvidenceId ?? "", "manual review evidence id"),
    invoice_line_ids_by_item_no: ensureStringRecord(parseJson(input.invoiceLineIdsJson || "{}"), "invoice line IDs JSON"),
    packing_list_line_ids_by_item_no: ensureStringRecord(
      parseJson(input.packingListLineIdsJson || "{}"),
      "packing list line IDs JSON",
    ),
    audit_record_id: optionalText(input.auditRecordId),
  };
}

export async function fetchDetailsMaterializeExecute(
  input: FetchShipmentInput<DetailsMaterializeExecuteRequest>,
): Promise<DetailMaterializationResult> {
  return fetchShipmentJson<DetailsMaterializeExecuteRequest, DetailMaterializationResult>(
    "details-materialize-execute",
    input,
  );
}

export async function fetchAllocationExecute(
  input: FetchShipmentInput<ShipmentAllocationExecuteRequest>,
): Promise<PersistedShipmentAllocationResult> {
  return fetchShipmentJson<ShipmentAllocationExecuteRequest, PersistedShipmentAllocationResult>(
    "allocation-calculate-execute",
    input,
  );
}

export async function fetchInvoiceExecute(
  input: FetchShipmentInput<InvoiceExecuteRequest>,
): Promise<PersistedInvoiceSetResult> {
  return fetchShipmentJson<InvoiceExecuteRequest, PersistedInvoiceSetResult>("invoice-execute", input);
}

export async function fetchDetailsPreview(input: FetchShipmentInput<DetailsPreviewPayload>): Promise<DetailRow[]> {
  return fetchShipmentJson<DetailsPreviewPayload, DetailRow[]>("details-materialize", input);
}

export async function fetchAllocationPreview(
  input: FetchShipmentInput<ShipmentAllocationInput>,
): Promise<ShipmentAllocation> {
  return fetchShipmentJson<ShipmentAllocationInput, ShipmentAllocation>("allocation-calculate", input);
}

export async function fetchInvoicePreview(input: FetchShipmentInput<InvoicePreviewPayload>): Promise<InvoiceSetSnapshot> {
  return fetchShipmentJson<InvoicePreviewPayload, InvoiceSetSnapshot>("invoice-preview", input);
}

export async function fetchOfficialGatePreview(
  input: FetchShipmentInput<OfficialGatePreviewPayload>,
): Promise<OfficialGatePreview> {
  return fetchShipmentJson<OfficialGatePreviewPayload, OfficialGatePreview>("official-gate", input);
}

export async function fetchShipmentWorklistList(
  input: FetchShipmentInput<ShipmentWorklistListPayload>,
): Promise<ShipmentWorklistListResult> {
  return fetchShipmentJson<ShipmentWorklistListPayload, ShipmentWorklistListResult>("worklist-list", input);
}

export async function fetchShipmentWorklistUpdateRow(
  input: FetchShipmentInput<ShipmentWorklistRowUpdatePayload>,
): Promise<ShipmentWorklistRow> {
  return fetchShipmentJson<ShipmentWorklistRowUpdatePayload, ShipmentWorklistRow>("worklist-row-update", input);
}

export async function fetchShipmentWorklistDuplicateRow(
  input: FetchShipmentInput<ShipmentWorklistRowDuplicatePayload>,
): Promise<ShipmentWorklistRow> {
  return fetchShipmentJson<ShipmentWorklistRowDuplicatePayload, ShipmentWorklistRow>("worklist-row-duplicate", input);
}

export function invoiceSnapshotTotal(snapshot: InvoiceSetSnapshot | null | undefined): string {
  const total = Number(snapshot?.invoice_total);
  return Number.isFinite(total) ? total.toFixed(2) : "-";
}

export function officialGateStatus(gate: OfficialGatePreview | null | undefined): "ready" | "blocked" {
  return gate?.can_generate_official_exports ? "ready" : "blocked";
}

async function fetchShipmentJson<TPayload, TResult>(
  kind: ShipmentEndpointKind,
  input: FetchShipmentInput<TPayload>,
): Promise<TResult> {
  const url = shipmentEndpoint(input.apiBaseUrl, kind);
  const fetcher = input.fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));

  let response: Response;
  try {
    response = await fetcher(url, {
      method: "POST",
      headers: {
        accept: "application/json",
        "content-type": "application/json",
      },
      body: JSON.stringify(input.payload),
    });
  } catch (error) {
    throw new ShipmentApiError(error instanceof Error ? error.message : "Network request failed");
  }

  if (!response.ok) {
    throw await shipmentErrorFromResponse(response);
  }

  return (await response.json()) as TResult;
}

async function shipmentErrorFromResponse(response: Response): Promise<ShipmentApiError> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return new ShipmentApiError(payload.detail, response.status);
    }
    const validationMessage = pydanticValidationMessage(payload.detail);
    if (validationMessage) {
      return new ShipmentApiError(validationMessage, response.status);
    }
  } catch {
    // Fall through to status text.
  }
  return new ShipmentApiError(response.statusText || "Shipment API request failed", response.status);
}

function pydanticValidationMessage(detail: unknown): string | null {
  if (!Array.isArray(detail)) {
    return null;
  }
  const messages = detail
    .map((entry) => {
      if (typeof entry !== "object" || entry === null || Array.isArray(entry)) {
        return null;
      }
      const record = entry as Record<string, unknown>;
      const msg = typeof record.msg === "string" ? record.msg : null;
      const loc = Array.isArray(record.loc)
        ? record.loc.filter((part) => part !== "body").map((part) => String(part)).join(".")
        : "";
      return msg ? `${loc || "request"}: ${msg}` : null;
    })
    .filter((message): message is string => Boolean(message));
  return messages.length > 0 ? messages.join("; ") : null;
}

function parseJson(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch (error) {
    throw new ShipmentApiError(error instanceof Error ? error.message : "Invalid JSON");
  }
}

function parseJsonArray(value: string, label: string): unknown[] {
  const parsed = parseJson(value);
  if (!Array.isArray(parsed)) {
    throw new ShipmentApiError(`${label} must be an array`);
  }
  return parsed;
}

function ensureRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ShipmentApiError(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}

function ensureStringRecord(value: unknown, label: string): Record<string, string> {
  const record = ensureRecord(value, label);
  return Object.fromEntries(Object.entries(record).map(([key, raw]) => [key, String(raw)]));
}

function requiredText(value: string | null | undefined, label: string): string {
  const trimmed = typeof value === "string" ? value.trim() : String(value ?? "").trim();
  if (!trimmed) {
    throw new ShipmentApiError(`${label} is required`);
  }
  return trimmed;
}

function optionalText(value?: string | number | null): string | null {
  if (value == null) {
    return null;
  }
  const trimmed = typeof value === "string" ? value.trim() : String(value).trim();
  return trimmed ? trimmed : null;
}

function optionalNumberish(value?: string | number | null): string | number | null {
  if (value == null) {
    return null;
  }
  if (typeof value === "number") {
    return value;
  }
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}
