from pydantic import ValidationError

from apps.agents.registry import SyntheticInput, TransientFailure, classify
from config.celery import app

from .services import claim, finish


@app.task(name="raos.synthetic_review", ignore_result=True)
def execute(task_id):
    task = claim(task_id)
    if task is None:
        return
    try:
        data = SyntheticInput.model_validate(task.payload)
        result = classify(task.id, data, task.attempts)
        finish(task.id, task.lease_token, output=result)
    except TransientFailure:
        finish(task.id, task.lease_token, error="transient")
    except ValidationError:
        finish(task.id, task.lease_token, error="invalid_output")
    except Exception:
        # Persist only a stable code. An interrupted attempt is also recoverable by lease.
        finish(task.id, task.lease_token, error="handler_failure")
