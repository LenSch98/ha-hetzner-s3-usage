"""S3 client."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from botocore.auth import S3SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
import pytest

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.hetzner_s3_usage import s3

EARLY = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("url", "params"),
    [
        ("https://fsn1.your-objectstorage.com/", {}),
        (
            "https://demo.fsn1.your-objectstorage.com/",
            {"versions": "", "key-marker": "a b+ü%/~*.txt", "encoding-type": "url"},
        ),
        (
            "https://demo.fsn1.your-objectstorage.com/big%20%2B%C3%A4/x",
            {"uploadId": "2~a/b="},
        ),
    ],
)
def test_signature_matches_botocore(url, params) -> None:
    now = datetime(2026, 12, 29, 20, 0, 0, tzinfo=UTC)
    query = s3._query(params)
    ours = s3.sign(url, query, "fsn1", "AK", "SK", now)
    request = AWSRequest("GET", f"{url}?{query}" if query else url)
    with patch("botocore.auth.get_current_datetime", return_value=now):
        S3SigV4Auth(Credentials("AK", "SK"), "s3", "fsn1").add_auth(request)
    assert ours["Authorization"] == request.headers["Authorization"]


async def test_usage_counts_everything(hass, filled) -> None:
    client = s3.S3Client(async_get_clientsession(hass), "k", "s")
    end = datetime.now(UTC) + timedelta(hours=10)
    usage = await client.usage("fsn1", "demo", EARLY, end)
    assert usage.objects == 3
    assert usage.current == 170_100
    assert usage.hidden == 200_000 + 80_000 + 500_000
    assert usage.total == 950_100
    assert usage.first == pytest.approx(datetime.now(UTC).timestamp(), abs=60)
    assert usage.earlier_byte_hours == pytest.approx(514_000 * 10, rel=0.01)
    assert usage.billed == 64_000 + 200_000 + 100_000 + 70_000 + 80_000 + 500_000


async def test_all_pages_are_read(hass, moto_s3) -> None:
    moto_s3.create_bucket(Bucket="many")
    for i in range(1003):
        moto_s3.put_object(Bucket="many", Key=f"chunk +ü{i:05}", Body=b"12345")
    client = s3.S3Client(async_get_clientsession(hass), "k", "s")
    with patch.object(client, "_get", wraps=client._get) as get:
        usage = await client.usage("fsn1", "many", EARLY, EARLY)
    assert get.call_count == 3  # two pages of versions, one of uploads
    assert usage.objects == 1003
    assert usage.current == 5015


async def test_refused(hass, moto_s3) -> None:
    client = s3.S3Client(async_get_clientsession(hass), "k", "s")
    with pytest.raises(s3.S3Error, match="NoSuchBucket"):
        await client.usage("fsn1", "missing", EARLY, EARLY)


async def test_redirect_is_no_success(hass, aioclient_mock) -> None:
    aioclient_mock.get(
        "https://fsn1.your-objectstorage.com/",
        status=301,
        text="<Error><Code>PermanentRedirect</Code></Error>",
    )
    client = s3.S3Client(async_get_clientsession(hass), "k", "s")
    with pytest.raises(s3.S3Error, match="PermanentRedirect"):
        await client.list_buckets("fsn1")


async def test_server_errors_are_retried(hass, aioclient_mock) -> None:
    aioclient_mock.get("https://fsn1.your-objectstorage.com/", status=503)
    client = s3.S3Client(async_get_clientsession(hass), "k", "s")
    with (
        patch.object(s3.asyncio, "sleep", AsyncMock()),
        pytest.raises(s3.S3ConnectionError, match="503"),
    ):
        await client.list_buckets("fsn1")
    assert aioclient_mock.call_count == 3
