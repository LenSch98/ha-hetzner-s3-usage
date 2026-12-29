"""Fixtures: a moto S3 server stands in for Hetzner."""

from unittest.mock import patch
from urllib.request import Request, urlopen

import boto3
from moto.server import ThreadedMotoServer
import pytest

from custom_components.hetzner_s3_usage import s3

# Started on import, because the test package blocks sockets once tests run.
_SERVER = ThreadedMotoServer(port=0, verbose=False)
_SERVER.start()
MOTO_URL = f"http://127.0.0.1:{_SERVER.get_host_and_port()[1]}"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    return


@pytest.fixture
def moto_s3(socket_enabled):
    """Empty the server, point the integration at it and return a boto3 client."""
    urlopen(Request(f"{MOTO_URL}/moto-api/reset", method="POST")).close()
    client = boto3.client(
        "s3",
        endpoint_url=MOTO_URL,
        region_name="us-east-1",
        aws_access_key_id="k",
        aws_secret_access_key="s",
    )
    with (
        patch.object(s3, "SERVICE_URL", f"{MOTO_URL}/"),
        patch.object(s3, "BUCKET_URL", f"{MOTO_URL}/{{bucket}}/"),
    ):
        yield client
    client.close()


@pytest.fixture
def filled(moto_s3):
    """Bucket with 3 objects, 1 old version, 1 delete marker, 1 open upload."""
    moto_s3.create_bucket(Bucket="demo")
    moto_s3.put_bucket_versioning(
        Bucket="demo", VersioningConfiguration={"Status": "Enabled"}
    )
    moto_s3.put_object(Bucket="demo", Key="a b+ü%.txt", Body=b"x" * 100)
    moto_s3.put_object(Bucket="demo", Key="v", Body=b"x" * 200_000)
    moto_s3.put_object(Bucket="demo", Key="v", Body=b"x" * 100_000)
    moto_s3.put_object(Bucket="demo", Key="z/ok", Body=b"x" * 70_000)
    moto_s3.put_object(Bucket="demo", Key="gone", Body=b"x" * 80_000)
    moto_s3.delete_object(Bucket="demo", Key="gone")
    upload = moto_s3.create_multipart_upload(Bucket="demo", Key="big +ä")
    moto_s3.upload_part(
        Bucket="demo",
        Key="big +ä",
        UploadId=upload["UploadId"],
        PartNumber=1,
        Body=b"x" * 500_000,
    )
    return moto_s3
