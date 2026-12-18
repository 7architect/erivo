import hashlib
import re

import orjson
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import DomainError
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.suspects.provider import Repository
from erivo.domains.suspects.repository import SuspectsRepository
from erivo.domains.suspects.schemas import (
    CodeownersAssignment,
    CodeownersPreview,
    CodeownersWarning,
    OwnerTarget,
)

_SEGMENT = re.compile(r"[\w.+@*?-]+")


def _supported_pattern(pattern: str) -> bool:
    if len(pattern) > 240:
        return False
    segments = pattern.removeprefix("/").removesuffix("/").split("/")
    return all(
        _SEGMENT.fullmatch(segment)
        and segment not in (".", "..")
        and ("**" not in segment or segment == "**")
        for segment in segments
    )


async def _parse_rules(
    ownership: OwnershipRepository, project_id: int, content: str, mapping: dict[str, OwnerTarget]
) -> tuple[list[CodeownersAssignment], list[CodeownersWarning]]:
    eligible: dict[OwnerTarget, bool] = {}
    rules: list[CodeownersAssignment] = []
    warnings: list[CodeownersWarning] = []
    for number, line in enumerate(content.splitlines(), start=1):
        tokens = line.partition("#")[0].split()
        if not tokens:
            continue
        if len(tokens) > 31:
            raise DomainError(422, "codeowners_limit", "Too many CODEOWNERS owners on a line")
        if len(warnings) + len(rules) >= 250:
            raise DomainError(422, "codeowners_limit", "Too many CODEOWNERS rules")
        pattern, *owners = tokens
        selected = {mapping[owner] for owner in owners if owner in mapping}
        if not owners or not _supported_pattern(pattern):
            warnings.append(
                CodeownersWarning(line=number, code="unsupported_pattern", owners=owners)
            )
        elif not selected:
            warnings.append(CodeownersWarning(line=number, code="unmapped_owner", owners=owners))
        elif len(selected) != 1:
            warnings.append(CodeownersWarning(line=number, code="ambiguous_owner", owners=owners))
        else:
            target = selected.pop()
            user_id = target if isinstance(target, int) else None
            team_id = int(target[5:]) if isinstance(target, str) else None
            if target not in eligible:
                eligible[target] = await ownership.eligible_assignee(
                    project_id, user_id=user_id, team_id=team_id
                )
            if not eligible[target]:
                warnings.append(
                    CodeownersWarning(line=number, code="invalid_member", owners=owners)
                )
                continue
            rules.append(
                CodeownersAssignment(
                    line=number, pattern=pattern, assignee_user_id=user_id, assignee_team_id=team_id
                )
            )

    return rules, warnings


async def build_preview(
    session: AsyncSession,
    project_id: int,
    repository: Repository,
    name: str,
    content: str,
    mapping: dict[str, OwnerTarget],
    *,
    lock: bool = False,
) -> CodeownersPreview:
    rules, warnings = await _parse_rules(OwnershipRepository(session), project_id, content, mapping)
    if warnings:
        return CodeownersPreview(source=name, rules=rules, warnings=warnings)

    existing = await SuspectsRepository(session).managed_rules(project_id, lock=lock)
    retained = {
        (position, rule.pattern, rule.assignee_user_id, rule.assignee_team_id)
        for position, rule in enumerate(rules)
    }
    revision = hashlib.sha256(
        orjson.dumps(
            [
                project_id,
                repository.provider,
                repository.path,
                repository.branch,
                name,
                content,
                sorted(mapping.items()),
                [rule.id for rule in existing],
            ]
        )
    ).hexdigest()
    return CodeownersPreview(
        source=name,
        rules=rules,
        warnings=[],
        revision=revision,
        disable_rule_ids=[
            -rule.id
            for rule in existing
            if (rule.position, rule.pattern, rule.assignee_user_id, rule.assignee_team_id)
            not in retained
        ],
    )
