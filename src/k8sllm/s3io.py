"""Thin S3 helpers. Credentials always come from the EC2 instance profile (no keys anywhere)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import boto3


@lru_cache(maxsize=1)
def client(region: str):
    return boto3.client("s3", region_name=region)


def put_bytes(cfg: dict, key: str, data: bytes) -> None:
    client(cfg["region"]).put_object(Bucket=cfg["bucket"], Key=key, Body=data)


def get_bytes(cfg: dict, key: str) -> bytes:
    return client(cfg["region"]).get_object(Bucket=cfg["bucket"], Key=key)["Body"].read()


def put_json(cfg: dict, key: str, obj) -> None:
    put_bytes(cfg, key, json.dumps(obj, indent=2).encode())


def get_json(cfg: dict, key: str):
    return json.loads(get_bytes(cfg, key))


def put_jsonl(cfg: dict, key: str, rows: list[dict]) -> None:
    put_bytes(cfg, key, ("\n".join(json.dumps(r) for r in rows) + "\n").encode())


def get_jsonl(cfg: dict, key: str) -> list[dict]:
    return [json.loads(line) for line in get_bytes(cfg, key).decode().splitlines() if line.strip()]


def exists(cfg: dict, key: str) -> bool:
    from botocore.exceptions import ClientError

    try:
        client(cfg["region"]).head_object(Bucket=cfg["bucket"], Key=key)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def list_keys(cfg: dict, prefix: str) -> list[str]:
    keys, token = [], None
    while True:
        kw = {"Bucket": cfg["bucket"], "Prefix": prefix}
        if token:
            kw["ContinuationToken"] = token
        resp = client(cfg["region"]).list_objects_v2(**kw)
        keys += [o["Key"] for o in resp.get("Contents", [])]
        if not resp.get("IsTruncated"):
            return keys
        token = resp["NextContinuationToken"]


def download_file(cfg: dict, key: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    client(cfg["region"]).download_file(cfg["bucket"], key, str(dest))
    return dest


def upload_file(cfg: dict, src: Path, key: str) -> None:
    client(cfg["region"]).upload_file(str(src), cfg["bucket"], key)
