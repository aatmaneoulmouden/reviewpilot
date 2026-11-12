"""Normalize the allowlisted rule from each pinned JSON format; discard raw text."""

import json
from uuid import uuid5

from app.validation.contracts import Diagnostic, MAX_DIAGNOSTICS
from app.validation.executor import Job, Reply
from app.validation.snapshot import stageable_path


WORKSPACE_INPUT = "/workspace/input/"


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous tool output")
    return result


def normalize(job: Job, reply: Reply) -> tuple[list[Diagnostic], bool]:
    if type(reply.output) is not bytes or len(reply.output) > job.limits.output_bytes:
        raise ValueError("Validation output limit")
    payload = json.loads(reply.output, object_pairs_hook=unique_object)
    if job.tool.id == "bandit":
        if not isinstance(payload, dict) or payload.get("errors") != []:
            raise ValueError("Incomplete Bandit scan")
        payload = payload.get("results")
    if not isinstance(payload, list) or (reply.exit_code == 0) != (not payload):
        raise ValueError("Invalid tool output")
    unique = {}
    for row in payload:
        if not isinstance(row, dict):
            raise ValueError("Invalid diagnostic")
        if job.tool.id == "ruff":
            loc = row.get("location")
            rule, line, severity = row.get("code"), loc.get("row") if isinstance(loc, dict) else None, None
        else:
            rule, line, severity = row.get("test_id"), row.get("line_number"), row.get("issue_severity")
            if severity not in ("LOW", "MEDIUM", "HIGH"):
                raise ValueError("Invalid severity")
        path = row.get("filename")
        if isinstance(path, str) and path.startswith(WORKSPACE_INPUT):
            path = path[len(WORKSPACE_INPUT):]
        if (rule != job.tool.rule or not isinstance(path, str) or not stageable_path(path)
                or path not in job.snapshot.files or type(line) is not int
                or not 1 <= line <= len(job.snapshot.files[path].splitlines())):
            raise ValueError("Invalid diagnostic reference")
        diagnostic = Diagnostic(id=uuid5(job.id, f"{rule}:{line}:{path}"), rule=rule,
                                path=path, line=line, severity=severity, message=job.tool.message)
        key = (path, line)
        if key in unique and unique[key] != diagnostic:
            raise ValueError("Conflicting duplicate diagnostics")
        unique[key] = diagnostic
    return [unique[key] for key in sorted(unique)[:MAX_DIAGNOSTICS]], len(unique) > MAX_DIAGNOSTICS
