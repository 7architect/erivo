import os
import secrets
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile


def persistent_secret(directory: Path) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    key = directory / ".secret-key"
    if not key.exists():
        database = directory / "erivo.db"
        if database.exists() and database.stat().st_size:
            raise ValueError("Existing Lite database: restore .secret-key or provide SECRET_KEY")
        with NamedTemporaryFile(dir=directory, mode="w") as temporary:
            temporary.write(secrets.token_urlsafe(48))
            temporary.flush()
            os.fsync(temporary.fileno())
            with suppress(FileExistsError):
                os.link(temporary.name, key)
    secret = key.read_text().strip()
    if len(secret) < 32:
        raise ValueError("Invalid Lite .secret-key: restore it from backup")
    return secret
