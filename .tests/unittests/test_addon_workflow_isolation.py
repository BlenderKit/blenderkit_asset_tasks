"""The job that runs an uploaded add-on gets no keys and no write access.

Keys belong only to the steps that download the add-on and post the results.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

import yaml
from helpers.testutils import ensure_src_on_path

WORKFLOWS = Path(ensure_src_on_path()) / ".github" / "workflows"
ADDON_ENTRYPOINTS = ("test_addon.py",)
READ_ONLY = {"read", "none"}


def runs_uploaded_code(job: dict[str, Any]) -> bool:
    return any(
        entrypoint in str(step.get("run", "")) for step in job.get("steps", []) for entrypoint in ADDON_ENTRYPOINTS
    )


def all_jobs() -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    found = []
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.extend((f"{path.name}:{name}", workflow, job) for name, job in workflow.get("jobs", {}).items())
    return found


def addon_jobs() -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    return [(label, workflow, job) for label, workflow, job in all_jobs() if runs_uploaded_code(job)]


class TestAddonJobs(unittest.TestCase):
    def setUp(self) -> None:
        self.jobs = addon_jobs()

    def test_the_add_on_job_is_found(self):
        self.assertTrue(self.jobs, "no workflow job runs test_addon.py; update ADDON_ENTRYPOINTS")

    def test_no_secrets_reach_the_job(self):
        for label, workflow, job in self.jobs:
            with self.subTest(job=label):
                workflow_env = json.dumps(workflow.get("env", {}))
                self.assertNotIn("secrets.", workflow_env, "workflow env is inherited by every job")
                self.assertNotIn("secrets", json.dumps(job))
                self.assertNotIn("github.token", json.dumps(job))

    def test_token_is_read_only(self):
        for label, _workflow, job in self.jobs:
            with self.subTest(job=label):
                permissions = job.get("permissions")
                self.assertIsInstance(permissions, dict, "set job permissions explicitly; the default token can write")
                self.assertLessEqual(set(permissions.values()), READ_ONLY)

    def test_checkout_does_not_keep_the_token(self):
        for label, _workflow, job in self.jobs:
            for step in job["steps"]:
                if str(step.get("uses", "")).startswith("actions/checkout"):
                    with self.subTest(job=label):
                        self.assertTrue(step.get("with", {}).get("persist-credentials") is False)

    def test_the_job_has_a_time_limit(self):
        for label, _workflow, job in self.jobs:
            with self.subTest(job=label):
                self.assertLessEqual(job.get("timeout-minutes", 360), 60)

    def test_other_jobs_give_keys_only_to_the_step_that_uses_them(self):
        workflow_names = {label.split(":")[0] for label, _workflow, _job in self.jobs}
        for label, _workflow, job in all_jobs():
            if label.split(":")[0] in workflow_names:
                with self.subTest(job=label):
                    self.assertNotIn("secrets", json.dumps(job.get("env", {})))

    def test_no_workflow_restores_a_cache(self):
        # Jobs share the repository's cache; every job installs its dependencies fresh, so none depends on another's.
        for label, _workflow, job in all_jobs():
            for step in job.get("steps", []):
                with self.subTest(job=label, step=step.get("name") or step.get("uses")):
                    self.assertFalse(str(step.get("uses", "")).startswith("actions/cache"))
                    self.assertNotIn("cache", step.get("with", {}))


if __name__ == "__main__":
    unittest.main()
