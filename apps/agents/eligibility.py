"""Code-owned workflow eligibility and data classification."""

from dataclasses import dataclass

from apps.core.controls import Denied
from apps.crm.models import Scope

from .roles import (
    COMMERCIAL,
    COMMUNICATION,
    MAIL_ROLES,
    MAIL_SCOPE,
    STANDING,
    STANDING_SCOPE,
    Role,
    resolve,
)


@dataclass(frozen=True)
class Workflow:
    root: Role
    scope: str
    classification: str
    delegates: tuple[Role, ...] = ()

    @property
    def roles(self):
        return (self.root, *self.delegates)


STANDING_WORKFLOWS = {
    (STANDING.key, STANDING.prompt.version): Workflow(
        STANDING, STANDING_SCOPE, "synthetic"
    )
}


STANDING_WORKFLOWS.update(
    {
        (role.key, role.prompt.version): Workflow(
            role,
            scope,
            "synthetic" if scope == Scope.SYNTHETIC else "approved_public_business",
        )
        for (scope, _phase), role in COMMERCIAL.items()
    }
)


STANDING_WORKFLOWS.update(
    {
        (r.key, r.prompt.version): Workflow(r, MAIL_SCOPE, "synthetic")
        for r in COMMUNICATION.values()
    }
)


def eligible(task, *, assigned=True):
    workflow = STANDING_WORKFLOWS.get((task.task_type, task.agent.prompt_version))
    if (
        not workflow
        or task.scope != workflow.scope
        or resolve(task.agent) != workflow.root
    ):
        raise Denied("workflow_denied")
    data = workflow.root.input_schema.model_validate(task.payload)
    if assigned and workflow.root.key in MAIL_ROLES:
        from apps.communications.workflow import trusted

        trusted(task)
    if assigned and workflow.scope in Scope.values:
        from apps.crm.workflow import job_for

        job = job_for(task)
        if (
            COMMERCIAL[(workflow.scope, job.phase)] != workflow.root
            or data.phase != job.phase
        ):
            raise Denied("workflow_denied")
    return workflow
