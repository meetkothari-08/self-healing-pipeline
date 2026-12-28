"""Presents a verified fix for human review. Nothing here can merge."""

import base64
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from healer.agent.schemas import Diagnosis, PatchProposal, SandboxResult
from healer.common.privacy import mask_ips
from healer.settings import Env

log = logging.getLogger(__name__)
_templates = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    undefined=StrictUndefined,
    keep_trailing_newline=True,
)  # Markdown output, so HTML escaping stays off


def render(template: str, **values: Any) -> str:
    return mask_ips(_templates.get_template(template).render(**values))


def pr_title(diagnosis: Diagnosis, incident_id: int) -> str:
    where = diagnosis.affected_objects[0] if diagnosis.affected_objects else "the pipeline"
    return f"[agent] Fix {diagnosis.root_cause.value} in {where} (incident #{incident_id})"


def open_pr(
    env: Env,
    run_id: UUID,
    folder: Path,
    diagnosis: Diagnosis,
    incidents: list[dict[str, Any]],
    proposal: PatchProposal,
    diff: str,
    sandbox: SandboxResult,
) -> str:
    """Write the PR to disk, and in github mode also open it. Returns a path or URL."""
    title = pr_title(diagnosis, incidents[0]["id"])
    body = render(
        "pr.md.j2",
        d=diagnosis,
        d_incidents=incidents,
        proposal=proposal,
        sandbox=sandbox,
        run_id=run_id,
    )
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "patch.diff").write_text(diff, encoding="utf-8", newline="\n")
    (folder / "pr.md").write_text(f"# {title}\n\n{body}", encoding="utf-8", newline="\n")
    if env.pr_mode == "local":
        return (folder / "pr.md").as_posix()
    return _open_github_pr(env, f"agent/inc-{run_id}", title, body, proposal)


def _open_github_pr(
    env: Env, branch: str, title: str, body: str, proposal: PatchProposal,
    transport: httpx.BaseTransport | None = None,
) -> str:  # fmt: skip
    """Create branch, commit and PR through the GitHub API.

    The edits are applied to the files as they are on GitHub, so the PR contains only the fix
    even if the running pipeline is slightly behind the repository.
    """
    headers = {
        "Authorization": f"Bearer {env.github_token.get_secret_value()}",
        "Accept": "application/vnd.github+json",
    }
    base_url = f"https://api.github.com/repos/{env.github_repo}"
    with httpx.Client(headers=headers, timeout=30, transport=transport) as http:

        def call(method: str, path: str, **kwargs: Any) -> Any:
            response = http.request(method, base_url + path, **kwargs)
            response.raise_for_status()
            return response.json()

        base = call("GET", "")["default_branch"]
        sha = call("GET", f"/git/ref/heads/{base}")["object"]["sha"]
        call("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": sha})
        for edit in proposal.edits:
            file = call("GET", f"/contents/{edit.path}", params={"ref": branch})
            text = base64.b64decode(file["content"]).decode("utf-8")
            if text.count(edit.old_text) != 1:
                raise RuntimeError(f"{edit.path} on GitHub differs from the running pipeline")
            new_text = text.replace(edit.old_text, edit.new_text)
            call(
                "PUT",
                f"/contents/{edit.path}",
                json={
                    "message": title,
                    "content": base64.b64encode(new_text.encode()).decode(),
                    "sha": file["sha"],
                    "branch": branch,
                },
            )
        pr = call(
            "POST", "/pulls", json={"title": title, "body": body, "head": branch, "base": base}
        )
        call("POST", f"/issues/{pr['number']}/labels", json={"labels": ["agent-proposed"]})
        return pr["html_url"]
