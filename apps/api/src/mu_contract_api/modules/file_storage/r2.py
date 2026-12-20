from __future__ import annotations

import base64
from contextlib import contextmanager
from typing import Any, BinaryIO, Iterator

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from mu_contract_api.modules.file_storage.schemas import (
    ByteRange,
    FileMetadata,
    ReplicaIntegrityError,
    ReplicaReceipt,
    ReplicaUnavailableError,
    ReplicaWriteUnknownError,
    build_content_disposition,
)


class R2ReplicaAdapter:
    def __init__(self, *, client: Any, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    def put(
        self,
        *,
        key: str,
        source: BinaryIO,
        size: int,
        metadata: FileMetadata,
    ) -> ReplicaReceipt:
        if size != metadata.byte_size:
            raise ReplicaIntegrityError("r2_expected_size_mismatch")
        parameters: dict[str, object] = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": source,
            "ContentLength": size,
            "Metadata": {"sha256": metadata.sha256},
        }
        if metadata.content_type:
            parameters["ContentType"] = metadata.content_type
        if metadata.content_md5:
            parameters["ContentMD5"] = base64.b64encode(
                bytes.fromhex(metadata.content_md5)
            ).decode("ascii")
        try:
            self.client.put_object(**parameters)
        except (ReadTimeoutError, EndpointConnectionError, ConnectionClosedError) as exc:
            raise ReplicaWriteUnknownError("r2_write_outcome_unknown") from exc
        except (ClientError, BotoCoreError) as exc:
            raise ReplicaUnavailableError("r2_write_failed") from exc

        receipt = self.head(key=key)
        if receipt is None:
            raise ReplicaWriteUnknownError("r2_write_not_visible")
        if receipt.byte_size != size or receipt.sha256 != metadata.sha256:
            raise ReplicaIntegrityError("r2_write_verification_failed")
        return receipt

    def head(self, *, key: str) -> ReplicaReceipt | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            error = exc.response.get("Error", {})
            code = str(error.get("Code", ""))
            status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0) or 0)
            if code in {"NoSuchKey", "NotFound", "404"} or status == 404:
                return None
            raise ReplicaUnavailableError("r2_head_failed") from exc
        except (BotoCoreError, OSError) as exc:
            raise ReplicaUnavailableError("r2_head_failed") from exc
        metadata = response.get("Metadata") or {}
        return ReplicaReceipt(
            key=key,
            byte_size=int(response.get("ContentLength") or 0),
            sha256=str(metadata.get("sha256") or ""),
            etag=str(response.get("ETag") or "").strip('"') or None,
        )

    @contextmanager
    def open(
        self,
        *,
        key: str,
        byte_range: ByteRange | None = None,
    ) -> Iterator[BinaryIO]:
        parameters: dict[str, object] = {"Bucket": self.bucket, "Key": key}
        if byte_range is not None:
            parameters["Range"] = f"bytes={byte_range.start}-{byte_range.end}"
        try:
            response = self.client.get_object(**parameters)
            body = response["Body"]
        except (ClientError, BotoCoreError, OSError) as exc:
            raise ReplicaUnavailableError("r2_read_failed") from exc
        try:
            yield body
        finally:
            body.close()

    def delete(self, *, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (ClientError, BotoCoreError, OSError) as exc:
            raise ReplicaUnavailableError("r2_delete_failed") from exc

    def authorize_single_put(
        self,
        *,
        key: str,
        metadata: FileMetadata,
        expires_seconds: int,
    ) -> dict[str, object]:
        parameters: dict[str, object] = {
            "Bucket": self.bucket,
            "Key": key,
            "ContentLength": metadata.byte_size,
            "Metadata": {"sha256": metadata.sha256},
        }
        headers = {
            "x-amz-meta-sha256": metadata.sha256,
        }
        if metadata.content_type:
            parameters["ContentType"] = metadata.content_type
            headers["Content-Type"] = metadata.content_type
        if metadata.content_md5:
            content_md5 = base64.b64encode(bytes.fromhex(metadata.content_md5)).decode("ascii")
            parameters["ContentMD5"] = content_md5
            headers["Content-MD5"] = content_md5
        try:
            url = self.client.generate_presigned_url(
                "put_object",
                Params=parameters,
                ExpiresIn=expires_seconds,
                HttpMethod="PUT",
            )
        except (ClientError, BotoCoreError, OSError, ValueError) as exc:
            raise ReplicaUnavailableError("r2_presign_failed") from exc
        return {"method": "PUT", "url": url, "headers": headers}

    def authorize_get(
        self,
        *,
        key: str,
        file_name: str,
        content_type: str | None,
        disposition: str,
        expires_seconds: int,
    ) -> str:
        parameters: dict[str, object] = {
            "Bucket": self.bucket,
            "Key": key,
            "ResponseContentDisposition": build_content_disposition(
                disposition,  # type: ignore[arg-type]
                file_name,
            ),
        }
        if content_type:
            parameters["ResponseContentType"] = content_type
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params=parameters,
                ExpiresIn=expires_seconds,
                HttpMethod="GET",
            )
        except (ClientError, BotoCoreError, OSError, ValueError) as exc:
            raise ReplicaUnavailableError("r2_presign_failed") from exc

    def create_multipart_upload(self, *, key: str, metadata: FileMetadata) -> str:
        parameters: dict[str, object] = {
            "Bucket": self.bucket,
            "Key": key,
            "Metadata": {"sha256": metadata.sha256},
            "ChecksumAlgorithm": "SHA256",
        }
        if metadata.content_type:
            parameters["ContentType"] = metadata.content_type
        try:
            response = self.client.create_multipart_upload(**parameters)
            upload_id = str(response.get("UploadId") or "").strip()
        except (ClientError, BotoCoreError, OSError) as exc:
            raise ReplicaUnavailableError("r2_multipart_create_failed") from exc
        if not upload_id:
            raise ReplicaUnavailableError("r2_multipart_create_failed")
        return upload_id

    def authorize_multipart_part(
        self,
        *,
        key: str,
        upload_id: str,
        part_number: int,
        checksum_sha256: str,
        expires_seconds: int,
    ) -> dict[str, object]:
        parameters = {
            "Bucket": self.bucket,
            "Key": key,
            "UploadId": upload_id,
            "PartNumber": part_number,
            "ChecksumSHA256": checksum_sha256,
        }
        try:
            url = self.client.generate_presigned_url(
                "upload_part",
                Params=parameters,
                ExpiresIn=expires_seconds,
                HttpMethod="PUT",
            )
        except (ClientError, BotoCoreError, OSError, ValueError) as exc:
            raise ReplicaUnavailableError("r2_part_presign_failed") from exc
        return {
            "method": "PUT",
            "url": url,
            "headers": {"x-amz-checksum-sha256": checksum_sha256},
        }

    def list_multipart_parts(self, *, key: str, upload_id: str) -> list[dict[str, object]]:
        parts: list[dict[str, object]] = []
        marker = 0
        try:
            while True:
                response = self.client.list_parts(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                    PartNumberMarker=marker,
                )
                for item in response.get("Parts") or []:
                    parts.append(
                        {
                            "part_number": int(item["PartNumber"]),
                            "etag": str(item.get("ETag") or "").strip('"'),
                            "checksum_sha256": str(item.get("ChecksumSHA256") or ""),
                        }
                    )
                if not response.get("IsTruncated"):
                    break
                marker = int(response.get("NextPartNumberMarker") or 0)
        except (ClientError, BotoCoreError, OSError, KeyError, ValueError) as exc:
            raise ReplicaUnavailableError("r2_part_list_failed") from exc
        return parts

    def complete_multipart_upload(
        self,
        *,
        key: str,
        upload_id: str,
        parts: list[dict[str, object]],
    ) -> None:
        payload = {
            "Parts": [
                {
                    "PartNumber": int(part["part_number"]),
                    "ETag": str(part["etag"]),
                    "ChecksumSHA256": str(part["checksum_sha256"]),
                }
                for part in parts
            ]
        }
        try:
            self.client.complete_multipart_upload(
                Bucket=self.bucket,
                Key=key,
                UploadId=upload_id,
                MultipartUpload=payload,
            )
        except (ClientError, BotoCoreError, OSError, KeyError, ValueError) as exc:
            raise ReplicaWriteUnknownError("r2_multipart_complete_unknown") from exc

    def abort_multipart_upload(self, *, key: str, upload_id: str) -> None:
        try:
            self.client.abort_multipart_upload(
                Bucket=self.bucket,
                Key=key,
                UploadId=upload_id,
            )
        except (ClientError, BotoCoreError, OSError) as exc:
            raise ReplicaUnavailableError("r2_multipart_abort_failed") from exc
