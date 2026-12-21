import os
from secrets import token_hex

import boto3
import pytest
from botocore.config import Config
from testcontainers.core.docker_client import DockerClient

from erivo.core.settings import Settings
from erivo.domains.events.storage import S3Storage, create_storage


@pytest.fixture
def s3_settings(monkeypatch, tmp_path):
    # Keep boto3 isolated from the operator's AWS profiles and cached default session.
    for name in list(os.environ):
        if name.startswith("AWS_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setenv("BOTO_CONFIG", str(tmp_path / "boto"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)

    docker = DockerClient()
    server = docker.run(
        "motoserver/moto:5.1.14",
        detach=True,
        ports={"5000/tcp": ("127.0.0.1", 0)},
        use_config_proxy=False,
    )
    try:
        settings = Settings(
            _env_file=None,
            DATABASE_URL="sqlite+aiosqlite:///:memory:",
            VALKEY_URL="",
            PRODUCTION=False,
            FILE_STORAGE="s3",
            S3_ENDPOINT=f"http://127.0.0.1:{docker.port(server.id, 5000)}",
            S3_BUCKET=f"erivo-{token_hex(8)}",
            S3_ACCESS_KEY=token_hex(10),
            S3_SECRET_KEY=token_hex(20),
        )
        client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            # Docker publishes the port before Moto starts accepting requests.
            config=Config(retries={"mode": "standard", "total_max_attempts": 7}),
        )
        try:
            client.create_bucket(Bucket=settings.S3_BUCKET)
        finally:
            client.close()
        yield settings
    finally:
        server.remove(force=True, v=True)
        docker.client.close()


@pytest.mark.integration
async def test_s3_attachment_round_trip(s3_settings):
    storage = await create_storage(s3_settings)
    assert isinstance(storage, S3Storage)
    key = "attachments/1/probe/file.bin"
    data = b"\x00erivo\xff\n"
    await storage.put(key, data)
    assert await storage.get(key) == data
    await storage.delete(key)
    with pytest.raises(FileNotFoundError):
        await storage.get(key)
