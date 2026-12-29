"""Minimal read-only S3 client: only the list calls this integration needs."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import hmac
import re
from urllib.parse import quote
from xml.etree import ElementTree as ET

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

LOCATIONS = ("fsn1", "nbg1", "hel1")
SERVICE_URL = "https://{location}.your-objectstorage.com/"
BUCKET_URL = "https://{bucket}.{location}.your-objectstorage.com/"

MIN_BILLED_OBJECT = 64_000
ATTEMPTS = 3
TIMEOUT = ClientTimeout(total=120)
EMPTY_HASH = hashlib.sha256(b"").hexdigest()

# Control characters in object names, which the server writes but XML 1.0 forbids.
FORBIDDEN_XML = re.compile(rb"&#x(?:0[0-8bce-f]|1[0-9a-f]);", re.IGNORECASE)


class S3ConnectionError(Exception):
    """The endpoint could not be reached or answered with a server error."""


class S3Error(Exception):
    """The endpoint refused the request."""

    def __init__(self, status: int, code: str) -> None:
        """Keep the S3 error code."""
        super().__init__(f"{code} (HTTP {status})")
        self.code = code


@dataclass
class Usage:
    """Storage used by one bucket, in bytes."""

    objects: int = 0  # current objects
    current: int = 0
    hidden: int = 0  # old versions and parts of unfinished uploads
    billed: int = 0  # everything, with the minimum billed object size
    # What today's objects tell about the time before the tracking started:
    first: float | None = None  # timestamp of the oldest one, not before the month
    earlier_byte_hours: float = 0.0

    @property
    def total(self) -> int:
        """Return all stored bytes."""
        return self.current + self.hidden


def sign(
    url: str, query: str, region: str, access_key: str, secret_key: str, now: datetime
) -> dict[str, str]:
    """Return the AWS Signature V4 headers for a GET without body."""
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    scope = f"{amz_date[:8]}/{region}/s3/aws4_request"
    parsed = URL(url)
    signed = "host;x-amz-content-sha256;x-amz-date"
    canonical = (
        f"GET\n{parsed.raw_path}\n{query}\n"
        f"host:{parsed.host_port_subcomponent}\n"
        f"x-amz-content-sha256:{EMPTY_HASH}\nx-amz-date:{amz_date}\n\n"
        f"{signed}\n{EMPTY_HASH}"
    )
    to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n"
        f"{hashlib.sha256(canonical.encode()).hexdigest()}"
    )
    key = f"AWS4{secret_key}".encode()
    for part in (*scope.split("/"), to_sign):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return {
        "x-amz-date": amz_date,
        "x-amz-content-sha256": EMPTY_HASH,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed}, Signature={key.hex()}"
        ),
    }


def _query(params: dict[str, str]) -> str:
    return "&".join(
        f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}"
        for k, v in sorted(params.items())
    )


def _parse(body: bytes) -> ET.Element:
    root = ET.fromstring(FORBIDDEN_XML.sub(b"?", body))
    for element in root.iter():
        element.tag = element.tag.rpartition("}")[2]
    return root


class S3Client:
    """List buckets and their contents."""

    def __init__(self, session: ClientSession, access_key: str, secret_key: str) -> None:
        """Store the credentials."""
        self._session = session
        self._access_key = access_key
        self._secret_key = secret_key

    async def _get(self, url: str, region: str, params: dict[str, str]) -> ET.Element:
        query = _query(params)
        target = URL(f"{url}?{query}" if query else url, encoded=True)
        for attempt in range(1, ATTEMPTS + 1):
            headers = sign(
                url, query, region, self._access_key, self._secret_key, datetime.now(UTC)
            )
            try:
                async with self._session.get(
                    target, headers=headers, timeout=TIMEOUT, allow_redirects=False
                ) as response:
                    body = await response.read()
                    status = response.status
                if status == 200:
                    return _parse(body)
                error = f"HTTP {status}"
            except (ClientError, TimeoutError, ET.ParseError) as err:
                status = 0
                error = f"{type(err).__name__}: {err}"
            if 200 < status < 500:
                try:
                    code = _parse(body).findtext("Code") or "Unknown"
                except ET.ParseError:
                    code = "Unknown"
                raise S3Error(status, code)
            if attempt < ATTEMPTS:
                await asyncio.sleep(2**attempt)
        raise S3ConnectionError(f"{target.host}: {error}")

    async def list_buckets(self, location: str) -> list[str]:
        """Return the names of the buckets the key owns at a location."""
        root = await self._get(SERVICE_URL.format(location=location), location, {})
        return [name.text or "" for name in root.iterfind("Buckets/Bucket/Name")]

    async def _pages(
        self, location: str, bucket: str, params: dict[str, str], markers: dict[str, str]
    ):
        """Yield all pages; markers maps request parameter to response element.

        No encoding-type is requested: Ceph then returns encoded names without
        saying so, and which ones differs between its versions.
        """
        url = BUCKET_URL.format(bucket=bucket, location=location)
        while True:
            root = await self._get(url, location, params)
            yield root
            if root.findtext("IsTruncated") != "true":
                return
            following = dict(params)
            for param, element in markers.items():
                following[param] = root.findtext(element) or ""
            if following == params:
                raise S3ConnectionError(f"{bucket}: listing does not advance")
            params = following

    async def check_access(self, location: str, bucket: str) -> None:
        """Raise unless the bucket can be measured."""
        url = BUCKET_URL.format(bucket=bucket, location=location)
        await self._get(url, location, {"versions": "", "max-keys": "1"})
        await self._get(url, location, {"uploads": "", "max-uploads": "1"})

    async def usage(
        self, location: str, bucket: str, start: datetime, end: datetime
    ) -> Usage:
        """Add up all versions and unfinished uploads of a bucket.

        Objects uploaded before end also count for the time from start to end.
        """
        usage = Usage()
        start_ts, end_ts = start.timestamp(), end.timestamp()
        async for page in self._pages(
            location,
            bucket,
            {"versions": ""},
            {"key-marker": "NextKeyMarker", "version-id-marker": "NextVersionIdMarker"},
        ):
            for version in page.iterfind("Version"):
                size = int(version.findtext("Size") or 0)
                billed = max(size, MIN_BILLED_OBJECT)
                usage.billed += billed
                modified = datetime.fromisoformat(version.findtext("LastModified") or "")
                since = max(modified.timestamp(), start_ts)
                if since < end_ts:
                    usage.first = min(since, usage.first or since)
                    usage.earlier_byte_hours += billed * (end_ts - since) / 3600
                if version.findtext("IsLatest") == "true":
                    usage.objects += 1
                    usage.current += size
                else:
                    usage.hidden += size

        async for page in self._pages(
            location,
            bucket,
            {"uploads": ""},
            {"key-marker": "NextKeyMarker", "upload-id-marker": "NextUploadIdMarker"},
        ):
            for upload in page.iterfind("Upload"):
                size = await self._upload_size(
                    location,
                    bucket,
                    upload.findtext("Key") or "",
                    upload.findtext("UploadId") or "",
                )
                usage.hidden += size
                usage.billed += size
        return usage

    async def _upload_size(
        self, location: str, bucket: str, key: str, upload_id: str
    ) -> int:
        url = BUCKET_URL.format(bucket=bucket, location=location) + quote(
            key, safe="/-_.~"
        )
        params = {"uploadId": upload_id}
        size = 0
        while True:
            try:
                root = await self._get(url, location, params)
            except S3Error as err:
                # Finished in the meantime; Ceph says NoSuchKey, AWS NoSuchUpload.
                if err.code in ("NoSuchKey", "NoSuchUpload"):
                    return 0
                raise
            size += sum(int(s.text or 0) for s in root.iterfind("Part/Size"))
            marker = root.findtext("NextPartNumberMarker") or ""
            if (
                root.findtext("IsTruncated") != "true"
                or marker == params.get("part-number-marker")
            ):
                return size
            params = {**params, "part-number-marker": marker}
