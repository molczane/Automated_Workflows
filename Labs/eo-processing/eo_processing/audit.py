"""Catalogue records for preparation and batch invocations."""
import os
import uuid

from .common import canonical, now


def attempt_environment(environment):
    image = os.environ.get("EO_PROCESSING_IMAGE_ID")
    return {**environment, "container_image": image} if image else environment


def record_workflow_event(connection, workflow_id, stage, evidence):
    connection.execute(
        "INSERT INTO live_workflow_events VALUES (?,?,?,?,?)",
        (uuid.uuid4().hex, workflow_id, now(), stage, canonical(evidence)),
    )


def workflow_record(connection, manifest):
    workflow_id = manifest["runtime"].get("workflow_id")
    if workflow_id is None:
        return None
    row = connection.execute(
        "SELECT * FROM live_workflows WHERE workflow_id=? AND batch_id=?",
        (workflow_id, manifest["batch_id"]),
    ).fetchone()
    if row is None:
        raise ValueError("Manifest workflow is not linked to this batch in the catalogue")
    return row


def start_operation(connection, manifest, operation, settings):
    workflow = workflow_record(connection, manifest)
    operation_id = uuid.uuid4().hex
    with connection:
        connection.execute(
            """INSERT INTO batch_operations
            (operation_id,batch_id,workflow_id,operation,started_at,settings_json)
            VALUES (?,?,?,?,?,?)""",
            (operation_id, manifest["batch_id"], workflow["workflow_id"] if workflow else None,
             operation, now(), canonical(settings)),
        )
    return operation_id


def finish_operation(connection, operation_id, result):
    connection.execute(
        "UPDATE batch_operations SET finished_at=?,result_json=? WHERE operation_id=?",
        (now(), canonical(result), operation_id),
    )
