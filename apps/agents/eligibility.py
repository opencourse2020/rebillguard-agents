"""Code-owned workflow eligibility and data classification."""

from dataclasses import dataclass

from apps.core.controls import Denied

from .roles import STANDING, STANDING_SCOPE, Role, resolve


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


def eligible(task):
    workflow = STANDING_WORKFLOWS.get((task.task_type, task.agent.prompt_version))
    if (
        not workflow
        or task.scope != workflow.scope
        or resolve(task.agent) != workflow.root
    ):
        raise Denied("workflow_denied")
    workflow.root.input_schema.model_validate(task.payload)
    return workflow
