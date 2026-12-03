"""Copy a VMI archive between configured S3 buckets without reading its bytes."""

from contextlib import closing

from dpw_vmi_adapter.programs import DpwVmiProgram


class CopyFailure(Exception):
    """A safe, classified S3 failure for persisted worker state."""

    def __init__(self, category: str, status: str = "", *, retryable: bool) -> None:
        super().__init__(category)
        self.category = category
        self.status = status
        self.retryable = retryable


def copy_document(
    *,
    source_bucket: str,
    destination: DpwVmiProgram,
    object_key: str,
    endpoint_url: str,
) -> None:
    """Copy one object to the program bucket under its original key."""
    if not object_key.startswith(destination.s3_destination_prefix):
        raise CopyFailure("destination_prefix_mismatch", retryable=False)

    import boto3  # type: ignore
    from botocore.config import Config  # type: ignore
    from botocore.exceptions import (  # type: ignore
        BotoCoreError,
        ClientError,
        ConnectionClosedError,
        ConnectTimeoutError,
        EndpointConnectionError,
        NoCredentialsError,
        ParamValidationError,
        PartialCredentialsError,
        ReadTimeoutError,
    )

    config = Config(
        connect_timeout=5,
        read_timeout=30,
        retries={"total_max_attempts": 1},
        s3={"addressing_style": "path" if endpoint_url else "auto"},
    )
    try:
        with closing(
            boto3.client(
                "s3",
                region_name=destination.s3_destination_region,
                endpoint_url=endpoint_url or None,
                config=config,
            )
        ) as client:
            client.copy_object(
                Bucket=destination.s3_destination_bucket,
                Key=object_key,
                CopySource={"Bucket": source_bucket, "Key": object_key},
            )
    except (NoCredentialsError, PartialCredentialsError, ParamValidationError) as error:
        raise CopyFailure("s3_configuration", retryable=False) from error
    except ClientError as error:
        response = error.response
        code = str(response.get("Error", {}).get("Code", ""))
        status = str(response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
        retryable = code not in {"NoSuchBucket", "AccessDenied", "InvalidAccessKeyId"} and (
            code in {"NoSuchKey", "RequestTimeout", "SlowDown", "Throttling"}
            or status in {"408", "429"}
            or status.startswith("5")
        )
        raise CopyFailure("s3_service", status, retryable=retryable) from error
    except (
        ConnectTimeoutError,
        ConnectionClosedError,
        EndpointConnectionError,
        ReadTimeoutError,
    ) as error:
        raise CopyFailure("s3_network", retryable=True) from error
    except BotoCoreError as error:
        raise CopyFailure("s3_configuration", retryable=False) from error
