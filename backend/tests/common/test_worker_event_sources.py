"""Every queue and stream moved onto the backend workers names an alias that serves it.

An event source mapping moves from a per-domain image function to a worker alias by
listing its consumer in `backend_queue_consumers` or `backend_stream_consumers`
(`terraform/lambda_backend.tf`). A name
the worker does not route, or a worker that can outlive the queue's visibility timeout,
would only show up once messages fail or are delivered twice. The Terraform is read as
text, the way `test_backend_role_grants.py` reads it, so nothing here needs the terraform
binary or a plan.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.lambda_worker import WORKER_ROUTES

TERRAFORM = Path(__file__).resolve().parents[2].parent / "terraform"

QUEUE_MODULES: dict[str, str] = {
    "integrations-events-consumer": "github_events_queue",
    "integrations-dispatch-consumer": "webhook_dispatch_queue",
    "integrations-email-consumer": "email_intake_queue",
    "integrations-import-consumer": "issue_import_queue",
    "workspaces-export-consumer": "workspace_export_queue",
}
"""Each moved consumer and the `terraform/sqs.tf` module that declares its queue."""


def _source(name: str) -> str:
    """The text of one file under `terraform/`, skipping when it is not checked out.

    Args:
        name: The file name, such as `sqs.tf`.

    Returns:
        The file's text.
    """
    path = TERRAFORM / name
    if not path.exists():
        pytest.skip(f"terraform/{name} is not present")
    return path.read_text()


def _list(source: str, local: str) -> list[str]:
    """The strings of one top-level list local.

    Args:
        source: The Terraform file's text.
        local: The local's name.

    Returns:
        The quoted strings the list holds, in order.
    """
    match = re.search(rf"^  {re.escape(local)} = \[(.*?)\]", source, re.S | re.M)
    assert match, f"terraform declares no {local}"
    return re.findall(r'"([^"]+)"', match.group(1))


def _number(source: str, pattern: str) -> int:
    """The first number a pattern captures.

    Args:
        source: The text to search.
        pattern: A regular expression with one group matching digits.

    Returns:
        The captured number.
    """
    match = re.search(pattern, source, re.S | re.M)
    assert match, f"nothing matches {pattern}"
    return int(match.group(1))


def test_every_moved_queue_consumer_is_an_alias_the_worker_routes() -> None:
    """Each listed consumer's alias has a route, so no batch reaches `UnknownWorkerAlias`."""
    consumers = _list(_source("lambda_backend.tf"), "backend_queue_consumers")

    assert sorted(consumers) == sorted(QUEUE_MODULES)
    assert {name.removesuffix("-consumer") for name in consumers} <= set(WORKER_ROUTES)


@pytest.mark.parametrize("consumer", sorted(QUEUE_MODULES))
def test_a_worker_finishes_before_its_queue_redelivers(consumer: str) -> None:
    """The worker's timeout is at most the queue's visibility timeout.

    A longer worker would still be handling a message when SQS hands it out again.

    Args:
        consumer: The moved consumer.
    """
    backend = _source("lambda_backend.tf")
    worker = "jobs" if consumer in _list(backend, "backend_job_functions") else "events"
    timeout = _number(backend, rf"^    {worker} = \{{.*?^      timeout\s+= (\d+)$")
    queue = re.search(rf'^module "{QUEUE_MODULES[consumer]}" \{{\n(.*?)^\}}', _source("sqs.tf"), re.S | re.M)

    assert queue, f"sqs.tf declares no {QUEUE_MODULES[consumer]}"
    assert timeout <= _number(queue.group(1), r"visibility_timeout_seconds\s+= (\d+)")


def test_the_mappings_are_retargeted_in_place() -> None:
    """The mappings keep their address on the image function's module and change only the target."""
    source = _source("lambda_domains.tf")

    assert (
        len(re.findall(r"function_name\s+= lookup\(local\.backend_event_source_targets, each\.key, null\)", source))
        == 2
    )
    assert "local.lambda_domain_stream_sources[each.key] : key => merge(source, {" in source
    assert "local.lambda_domain_sqs_sources[each.key] : key => merge(source, {" in source


def test_the_worker_role_reads_the_moved_queues() -> None:
    """The worker role is granted the three actions a queue mapping polls with."""
    source = _source("lambda_backend_roles.tf")
    statement = re.search(r'Sid\s+= "ReceiveFromTheConsumedQueues"(.*?)\},', source, re.S)

    assert statement, "the worker role has no grant on the consumed queues"
    for action in ("sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"):
        assert f'"{action}"' in statement.group(1)
    assert "local.backend_queue_source_arns" in statement.group(1)


def test_every_consumer_with_a_stream_is_moved_to_a_routed_alias() -> None:
    """The moved list is every stream consumer the catalog declares, and each alias has a route.

    A consumer added to `lambda_domain_stream_sources` but left off the list would keep
    its mapping on an image function that STUP-1211 deletes.
    """
    consumers = _list(_source("lambda_backend.tf"), "backend_stream_consumers")
    sources = re.search(r"^  lambda_domain_stream_sources = \{(.*?)^  \}", _source("lambda_domains.tf"), re.S | re.M)

    assert sources, "lambda_domains.tf declares no lambda_domain_stream_sources"
    assert sorted(consumers) == sorted(set(re.findall(r'name == "([^"]+)"', sources.group(1))))
    aliases = {"issues-rollup" if name == "issues" else name.removesuffix("-consumer") for name in consumers}
    assert aliases <= set(WORKER_ROUTES)


def test_the_worker_role_reads_the_moved_streams_and_parks_their_failures() -> None:
    """The worker role can poll the streams and send a given-up batch to its dead letter queue."""
    source = _source("lambda_backend_roles.tf")
    read = re.search(r'Sid\s+= "ReadTheConsumedStreams"(.*?)\},', source, re.S)
    park = re.search(r'Sid\s+= "ParkFailedStreamRecords"(.*?)\},', source, re.S)

    assert read, "the worker role has no grant on the consumed streams"
    assert park, "the worker role cannot park failed stream records"
    for action in ("DescribeStream", "GetRecords", "GetShardIterator", "ListStreams"):
        assert f'"dynamodb:{action}"' in read.group(1)
    assert "local.backend_stream_source_arns" in read.group(1)
    assert "local.backend_stream_failure_arns" in park.group(1)
