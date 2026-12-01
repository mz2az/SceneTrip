"""PRD 삭제 허용 규칙을 클라우드 없이 검사한다.

MZ2AZ-364(2026-10-13)는 PRD 삭제를 막았고, 서비스 종료 결정(MZ2AZ-603, 2026-12-01)으로
PRD 도 정확한 삭제 확인값(DELETE prd <계정>)이 있으면 지울 수 있게 열었다.
"""

import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.aws.tests.fixtures import valid_settings

BOOTSTRAP_ROLE = "arn:aws:iam::123456789012:role/bootstrap"


def prd_settings():
    return valid_settings(
        environment="prd",
        role="arn:aws:iam::123456789012:role/scenetrip-prd-deploy",
        domain="api.example.com",
    )


def environment_options(workflow):
    root = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
    source = (root / ".github/workflows" / workflow).read_text()
    block = re.search(
        r"^      environment:\n((?:        .*\n)+)", source, flags=re.MULTILINE
    )
    if block is None:
        raise AssertionError(f"{workflow} 에 environment 입력이 없습니다")
    options = re.search(r"^        options: \[(.*)\]$", block.group(1), re.MULTILINE)
    if options is None:
        raise AssertionError(f"{workflow} environment 입력에 options 가 없습니다")
    return [item.strip() for item in options.group(1).split(",")]


class PrdTeardownProtectionTest(unittest.TestCase):
    def test_no_environment_is_protected(self):
        from tools.aws.teardown_options import PROTECTED_ENVIRONMENTS

        self.assertEqual(PROTECTED_ENVIRONMENTS, ())

    def test_prd_destroy_is_allowed_with_correct_confirmation(self):
        from tools.aws.teardown_options import validate_teardown

        settings = prd_settings()
        env = {
            "AWS_DELETE_CONFIRMATION": f"DELETE prd {settings.account}",
            "AWS_BOOTSTRAP_ROLE_ARN": BOOTSTRAP_ROLE,
        }
        for scope in ("service", "bootstrap"):
            with self.subTest(scope=scope), patch.dict("os.environ", env, clear=True):
                validate_teardown(settings, scope, "destroy", "retain", "false")

    def test_prd_destroy_is_refused_without_or_with_wrong_confirmation(self):
        from tools.aws.teardown_options import validate_teardown

        settings = prd_settings()
        confirmations = {
            "missing": None,
            "wrong environment": f"DELETE dev {settings.account}",
            "wrong account": "DELETE prd 000000000000",
        }
        for scope in ("service", "bootstrap"):
            for label, confirmation in confirmations.items():
                env = {"AWS_BOOTSTRAP_ROLE_ARN": BOOTSTRAP_ROLE}
                if confirmation is not None:
                    env["AWS_DELETE_CONFIRMATION"] = confirmation
                with (
                    self.subTest(scope=scope, confirmation=label),
                    patch.dict("os.environ", env, clear=True),
                    self.assertRaises(ValueError),
                ):
                    validate_teardown(settings, scope, "destroy", "retain", "false")

    def test_prd_plan_is_still_allowed(self):
        from tools.aws.teardown_options import validate_teardown

        settings = prd_settings()
        with patch.dict("os.environ", {}, clear=True):
            validate_teardown(settings, "service", "plan", "retain", "false")
        with patch.dict(
            "os.environ", {"AWS_BOOTSTRAP_ROLE_ARN": BOOTSTRAP_ROLE}, clear=True
        ):
            validate_teardown(settings, "bootstrap", "plan", "retain", "false")

    def test_dev_destroy_is_unchanged(self):
        from tools.aws.teardown_options import validate_teardown

        settings = valid_settings()
        for scope in ("service", "bootstrap"):
            with patch.dict(
                "os.environ",
                {
                    "AWS_DELETE_CONFIRMATION": f"DELETE dev {settings.account}",
                    "AWS_BOOTSTRAP_ROLE_ARN": BOOTSTRAP_ROLE,
                },
                clear=True,
            ):
                validate_teardown(settings, scope, "destroy", "retain", "false")
            with (
                self.subTest(scope=scope),
                patch.dict(
                    "os.environ",
                    {
                        "AWS_DELETE_CONFIRMATION": f"DELETE prd {settings.account}",
                        "AWS_BOOTSTRAP_ROLE_ARN": BOOTSTRAP_ROLE,
                    },
                    clear=True,
                ),
                self.assertRaises(ValueError),
            ):
                validate_teardown(settings, scope, "destroy", "retain", "false")


class PrdWorkflowProtectionTest(unittest.TestCase):
    def test_destroy_workflow_offers_dev_and_prd(self):
        self.assertEqual(environment_options("aws-destroy.yml"), ["dev", "prd"])

    def test_deploy_and_bootstrap_still_offer_dev_and_prd(self):
        for workflow in ("aws-deploy.yml", "aws-bootstrap.yml"):
            with self.subTest(workflow=workflow):
                self.assertEqual(environment_options(workflow), ["dev", "prd"])
