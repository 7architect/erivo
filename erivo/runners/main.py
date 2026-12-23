import argparse
import asyncio
import getpass
import json
import logging
import signal
import sys

from erivo.core.settings import Settings


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


async def background(settings: Settings) -> None:
    from erivo.core.container import create_container
    from erivo.runners.lifecycle import running

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signal_number, stop.set)
    container = create_container(settings)
    async with running(container):
        await stop.wait()


async def manage_account(
    settings: Settings, command: str, email: str, password: str, clear_factor: bool
) -> None:
    from erivo.core.container import create_container
    from erivo.domains.identity.service import IdentityService

    container = create_container(settings)
    try:
        service = await container.get(IdentityService)
        if command == "reset-password":
            await service.admin_reset(email, password, clear_factor=clear_factor)
            print("Password updated. Sessions and API tokens revoked.")
            return
        user = await service.create_user(email, password, is_superuser=command == "create-admin")
        print({"id": user.id, "email": user.email, "is_superuser": user.is_superuser})
    finally:
        await container.close()


async def create_token(settings: Settings, email: str, name: str, scopes: list[str]) -> None:
    from erivo.core.container import create_container
    from erivo.core.db import Database
    from erivo.domains.identity.repository import IdentityRepository
    from erivo.domains.identity.service import IdentityService

    container = create_container(settings)
    try:
        database = await container.get(Database)
        async with database.session() as session:
            user = await IdentityRepository(session).find_user_by_email(email)
        if user is None:
            raise SystemExit(f"user not found: {email}")
        service = await container.get(IdentityService)
        token = await service.issue_token(user.id, name, scopes)
        print({"id": token.id, "name": token.name, "scopes": token.scopes, "token": token.token})
    finally:
        await container.close()


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from erivo.mcp.main import main as mcp_main

        mcp_main(sys.argv[2:])
        return

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "run",
            "create-admin",
            "create-user",
            "reset-password",
            "create-token",
            "migrate",
            "mcp",
        ],
        default="run",
        nargs="?",
    )
    parser.add_argument("--email")
    parser.add_argument(
        "--clear-factor",
        action="store_true",
        help="Remove a lost authenticator during an administrative password reset",
    )
    parser.add_argument("--name", default="mcp")
    parser.add_argument(
        "--scopes",
        default="org:read,project:read,project:releases,event:read,event:write",
    )
    args = parser.parse_args()
    settings = Settings()
    configure_logging()

    if args.command == "migrate":
        from erivo.runners.migrate import main as migrate

        migrate()
        return

    if args.clear_factor and args.command != "reset-password":
        parser.error("--clear-factor requires reset-password")

    if args.command in ("create-user", "create-admin", "reset-password"):
        email = args.email or input("Email: ")
        password = getpass.getpass("Password: ")
        if not 8 <= len(password) <= 1024:
            parser.error("Password must be 8 to 1024 characters")
        asyncio.run(manage_account(settings, args.command, email, password, args.clear_factor))
        return

    if args.command == "create-token":
        if not args.email:
            parser.error("--email is required")
        scopes = [scope.strip() for scope in args.scopes.split(",") if scope.strip()]
        if "*" in scopes and len(scopes) != 1:
            parser.error("--scopes: '*' must be the only scope")
        asyncio.run(create_token(settings, args.email, args.name, scopes))
        return

    if settings.SERVER_ROLE in ("api", "all"):
        from granian import Granian
        from granian.constants import Interfaces, Loops
        from granian.log import LogLevels

        workers = (
            settings.SERVER_WORKERS if settings.SERVER_ROLE == "api" and not settings.lite else 1
        )
        Granian(
            "erivo.runners.api:create_app",
            address=settings.HOST,
            port=settings.PORT,
            interface=Interfaces.ASGI,
            workers=workers,
            loop=Loops.uvloop,
            factory=True,
            log_enabled=True,
            log_access=False,
            log_level=LogLevels.info,
            respawn_failed_workers=True,
            workers_kill_timeout=60,
        ).serve()
        return

    asyncio.run(background(settings))


if __name__ == "__main__":
    main()
