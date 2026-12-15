"""Shared AWS / DynamoDB client, pagination, counter, and error utilities."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from typing import Any

from .dynamodb_serde import deserialize_item, from_attr


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_boto3_client(
    service_name: str,
    *,
    region_name: str | None = None,
    profile_name: str | None = None,
) -> Any:
    import boto3

    resolved_region = region_name or os.environ.get("AWS_REGION", "ap-northeast-1")
    resolved_profile = profile_name if profile_name is not None else os.environ.get("AWS_PROFILE")
    session = (
        boto3.Session(profile_name=resolved_profile, region_name=resolved_region)
        if resolved_profile
        else boto3.Session(region_name=resolved_region)
    )
    return session.client(service_name)


def scan_all(dynamodb_client: Any, table_name: str) -> list[dict[str, Any]]:
    """Paginate DynamoDB Scan until LastEvaluatedKey is exhausted."""
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {"TableName": table_name}
    while True:
        resp = dynamodb_client.scan(**kwargs)
        for raw in resp.get("Items", []):
            parsed = deserialize_item(raw)
            if parsed is not None:
                items.append(parsed)
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items


def query_all(
    dynamodb_client: Any,
    table_name: str,
    *,
    key_condition: str,
    attr_values: dict[str, Any],
    index_name: str | None = None,
    scan_index_forward: bool = True,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Paginate DynamoDB Query until LastEvaluatedKey is exhausted or limit reached.

    Returns ``(items, page_count)``.
    """
    items: list[dict[str, Any]] = []
    pages = 0
    kwargs: dict[str, Any] = {
        "TableName": table_name,
        "KeyConditionExpression": key_condition,
        "ExpressionAttributeValues": attr_values,
        "ScanIndexForward": scan_index_forward,
    }
    if index_name:
        kwargs["IndexName"] = index_name

    while True:
        resp = dynamodb_client.query(**kwargs)
        pages += 1
        for raw in resp.get("Items", []):
            parsed = deserialize_item(raw)
            if parsed is not None:
                items.append(parsed)
                if limit is not None and len(items) >= limit:
                    return items, pages
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items, pages


def allocate_counter(
    dynamodb_client: Any,
    counters_table_name: str,
    counter_name: str,
    count: int = 1,
) -> list[int]:
    """Atomically increment a named numeric counter and return allocated IDs."""
    resp = dynamodb_client.update_item(
        TableName=counters_table_name,
        Key={"counterName": {"S": counter_name}},
        UpdateExpression="ADD #v :inc",
        ExpressionAttributeNames={"#v": "value"},
        ExpressionAttributeValues={":inc": {"N": str(count)}},
        ReturnValues="UPDATED_NEW",
    )
    end_value = int(from_attr(resp["Attributes"]["value"]))
    start_value = end_value - count + 1
    return list(range(start_value, end_value + 1))


def normalize_first_player(value: Any) -> int | None:
    if value is None or value == "":
        return None
    parsed = int(value)
    if parsed not in (1, 2):
        raise ValueError("first_player must be 1, 2, or None.")
    return parsed


def extract_cancellation_reasons(exc: Exception) -> list[str]:
    response = getattr(exc, "response", None) or {}
    reasons = response.get("CancellationReasons") or []
    return [r.get("Code", "None") for r in reasons]


def is_transaction_canceled(exc: Exception) -> bool:
    response = getattr(exc, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    return code == "TransactionCanceledException" or exc.__class__.__name__ == "TransactionCanceledException"


def is_conditional_check_failed(exc: Exception) -> bool:
    response = getattr(exc, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    return code == "ConditionalCheckFailedException" or exc.__class__.__name__ == "ConditionalCheckFailedException"
