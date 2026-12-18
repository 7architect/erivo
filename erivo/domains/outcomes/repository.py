from datetime import datetime

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import insert_for
from erivo.domains.outcomes.models import Outcome


class OutcomeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_many(self, rows: list[dict[str, object]]) -> None:
        if not rows:
            return
        statement = insert_for(self._session, Outcome).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[
                Outcome.project_id,
                Outcome.bucket,
                Outcome.category,
                Outcome.outcome,
                Outcome.reason,
            ],
            set_={"count": Outcome.count + statement.excluded.count},
        )
        await self._session.execute(statement)

    async def list_for_project(self, project_id: int) -> list[Outcome]:
        statement = select(Outcome).where(Outcome.project_id == project_id).order_by(Outcome.bucket)
        return list((await self._session.scalars(statement)).all())

    async def list_for_organization(
        self,
        project_ids: Select[tuple[int]],
    ) -> list[tuple[datetime, str, str, str, int]]:
        statement = (
            select(
                Outcome.bucket,
                Outcome.category,
                Outcome.outcome,
                Outcome.reason,
                func.sum(Outcome.count).label("count"),
            )
            .where(Outcome.project_id.in_(project_ids))
            .group_by(
                Outcome.bucket,
                Outcome.category,
                Outcome.outcome,
                Outcome.reason,
            )
            .order_by(Outcome.bucket)
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], row[1], row[2], row[3], int(row[4])) for row in rows]
