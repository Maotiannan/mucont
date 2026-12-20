import { workspaceKeyPrefix } from "./auth.ts";
export type DurableUploadCompletedPart = {
  partNumber: number;
  etag: string;
  checksumSha256: string;
};

export type DurableUploadMetadata = {
  sessionId: string;
  versionId: string;
  updatedAt: string;
  completedParts: DurableUploadCompletedPart[];
};

export type DurableUploadStore = {
  get: (key: string) => Promise<DurableUploadMetadata | null>;
  put: (key: string, value: DurableUploadMetadata) => Promise<void>;
  delete: (key: string) => Promise<void>;
};

export type DurableUploadSessionIdentity = {
  actorId: string;
  ownerType: string;
  ownerId: string;
  ownerRole: string;
  fileName: string;
  byteSize: number;
  lastModified: number;
  sha256: string;
};

const DATABASE_NAME = "mu-contract-durable-uploads";
const DATABASE_VERSION = 1;
const STORE_NAME = "sessions";

export function durableUploadSessionKey(identity: DurableUploadSessionIdentity): string {
  return [
    identity.actorId,
    identity.ownerType,
    identity.ownerId,
    identity.ownerRole,
    identity.fileName,
    String(identity.byteSize),
    String(identity.lastModified),
    identity.sha256,
  ].map((value) => encodeURIComponent(value)).join("|");
}

export function createMemoryDurableUploadStore(): DurableUploadStore {
  const records = new Map<string, DurableUploadMetadata>();
  return {
    async get(key) {
      const value = records.get(key);
      return value ? structuredClone(value) : null;
    },
    async put(key, value) {
      records.set(key, structuredClone(value));
    },
    async delete(key) {
      records.delete(key);
    },
  };
}

export function createIndexedDbDurableUploadStore(): DurableUploadStore {
  if (typeof indexedDB === "undefined") {
    return createMemoryDurableUploadStore();
  }
  return {
    async get(key) {
      return runRequest<DurableUploadMetadata | undefined>("readonly", (store) => store.get(key))
        .then((value) => value ?? null);
    },
    async put(key, value) {
      await runRequest("readwrite", (store) => store.put(value, key));
    },
    async delete(key) {
      await runRequest("readwrite", (store) => store.delete(key));
    },
  };
}

let databasePromise: Promise<IDBDatabase> | null = null;

function openDatabase(): Promise<IDBDatabase> {
  if (databasePromise) {
    return databasePromise;
  }
  databasePromise = new Promise((resolve, reject) => {
    const request = indexedDB.open(workspaceKeyPrefix() + DATABASE_NAME, DATABASE_VERSION);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("cannot open upload metadata store"));
  });
  return databasePromise;
}

async function runRequest<T>(
  mode: IDBTransactionMode,
  operation: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const database = await openDatabase();
  return new Promise<T>((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, mode);
    const request = operation(transaction.objectStore(STORE_NAME));
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("upload metadata operation failed"));
    transaction.onabort = () => reject(transaction.error ?? new Error("upload metadata transaction aborted"));
  });
}

export const durableUploadStore = createIndexedDbDurableUploadStore();
