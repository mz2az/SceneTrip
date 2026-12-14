"""파드가 내려갈 때 새 요청이 거부되는 틈을 막는 설정의 명세 검사.

파드가 종료 신호를 받은 뒤에도 로드밸런서(ALB)·Service 명단에서 빠지기까지 잠깐 요청이 더 들어온다.
그 사이 앱이 이미 닫혀 있으면 요청이 거부된다. 그래서:

- scene-api·gateway 컨테이너는 종료 직전 15초를 기다린다 — 쿠버네티스 내장 sleep 동작
  (lifecycle.preStop.sleep.seconds: 15). 이미지에 셸이 없을 수 있어 exec 로 sleep 명령을 부르지 않는다.
- scene-api·gateway 파드는 종료 유예 시간(terminationGracePeriodSeconds)이 60초다
  (대기 15초 + Spring 정상 종료 기본 30초보다 길게).
- trip-guide 는 바꾸지 않는다 — preStop 이 없고 terminationGracePeriodSeconds 를 적지 않는다
  (한 벌·Recreate 라 대기는 끊김만 늘린다).
- DEV(replicas 1)·PRD(replicas 2) 렌더 모두 위가 성립한다.

구현이 아니라 명세를 기준으로 쓴다. 차트는 Bazel 이 받은 helm 으로 실제로 그린다.
"""

import json
import re
import subprocess
import unittest

from tools.aws.tests.test_node_packing import (
    block,
    documents,
    helm,
    indent,
    named,
    scalar,
    workspace,
)
from tools.aws.tests.test_public_ingress import chart_values

DRAINED = ("scene-api", "gateway")
ENVIRONMENTS = {"dev": "1", "prd": "2"}


def render(environment):
    chart = workspace() / "platform/helm/scenetrip"
    command = [
        helm(),
        "template",
        "scenetrip",
        str(chart),
        "--namespace",
        "scenetrip",
        "--values",
        str(chart / "values.yaml"),
        "--values",
        str(chart / f"values-{environment}.yaml"),
        "--values",
        "-",
    ]
    process = subprocess.run(
        command,
        input=json.dumps(chart_values()),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    if process.returncode != 0:
        raise AssertionError(f"helm template 실패: {process.stderr}")
    return documents(process.stdout)


def container_lines(doc, container):
    """문서 안 컨테이너 container 항목의 줄들(「- name:」 줄 다음부터 항목이 끝날 때까지)과 항목 들여쓰기."""
    lines = doc.splitlines()
    starts = [
        i
        for i, line in enumerate(lines)
        if re.fullmatch(rf"\s*- name: \"?{re.escape(container)}\"?\s*", line)
    ]
    if len(starts) != 1:
        raise AssertionError(f"컨테이너 {container} 가 {len(starts)} 개입니다")
    start = starts[0]
    item = indent(lines[start])
    body = []
    for line in lines[start + 1 :]:
        if line.strip() and indent(line) <= item:
            break
        body.append(line)
    return body, item


def container_lifecycle(doc, container):
    """컨테이너의 lifecycle 아래를 중첩 dict 로. 없으면 None.

    예: {"preStop": {"sleep": {"seconds": "15"}}}
    """
    body, item = container_lines(doc, container)
    for i, line in enumerate(body):
        if line.strip() == "lifecycle:" and indent(line) == item + 2:
            return nested(block(body, i))
    return None


def nested(lines):
    """들여쓰기로 된 「키: 값」 줄들을 중첩 dict 로(목록 항목은 「- 」 를 떼고 같은 dict 에 넣는다)."""
    root = {}
    stack = [(-1, root)]
    for line in lines:
        text = line.strip().removeprefix("- ")
        depth = indent(line)
        while stack and stack[-1][0] >= depth:
            stack.pop()
        key, _, value = text.partition(":")
        parent = stack[-1][1]
        if value.strip():
            parent[key.strip()] = scalar(value)
        else:
            child = {}
            parent[key.strip()] = child
            stack.append((depth, child))
    return root


def grace_period(doc):
    """파드 spec 의 terminationGracePeriodSeconds 값들(문자열 목록)."""
    return re.findall(r"(?m)^\s*terminationGracePeriodSeconds:\s*\"?(\d+)\"?\s*$", doc)


class GracefulDrainChartTest(unittest.TestCase):
    """scenetrip 차트가 그리는 Deployment 의 종료 대기 설정."""

    @classmethod
    def setUpClass(cls):
        cls.docs = {environment: render(environment) for environment in ENVIRONMENTS}

    def deployment(self, environment, name):
        return named(self.docs[environment], "Deployment", name)

    def test_replicas_match_environment(self):
        # 전제: DEV 는 한 벌, PRD 는 두 벌로 그려진다.
        for environment, replicas in ENVIRONMENTS.items():
            for name in DRAINED:
                with self.subTest(environment=environment, name=name):
                    self.assertRegex(
                        self.deployment(environment, name),
                        rf"(?m)^  replicas: {replicas}\s*$",
                    )

    def test_drained_containers_sleep_15_seconds_before_stop(self):
        for environment in ENVIRONMENTS:
            for name in DRAINED:
                with self.subTest(environment=environment, name=name):
                    lifecycle = container_lifecycle(
                        self.deployment(environment, name), name
                    )
                    self.assertEqual(
                        lifecycle, {"preStop": {"sleep": {"seconds": "15"}}}
                    )

    def test_drained_containers_do_not_use_exec_sleep(self):
        # 이미지에 셸이 없을 수 있다 — exec 로 sleep 명령을 부르지 않는다.
        for environment in ENVIRONMENTS:
            for name in DRAINED:
                with self.subTest(environment=environment, name=name):
                    body, _ = container_lines(self.deployment(environment, name), name)
                    self.assertFalse(
                        any(line.strip() == "exec:" for line in body),
                        f"{name} 컨테이너에 exec 가 있습니다",
                    )

    def test_drained_pods_grace_period_is_60_seconds(self):
        for environment in ENVIRONMENTS:
            for name in DRAINED:
                with self.subTest(environment=environment, name=name):
                    self.assertEqual(
                        grace_period(self.deployment(environment, name)), ["60"]
                    )

    def test_grace_period_longer_than_sleep_plus_spring_shutdown(self):
        # 대기 15초 + Spring 정상 종료 기본 30초 = 45초보다 길어야 한다.
        for environment in ENVIRONMENTS:
            for name in DRAINED:
                with self.subTest(environment=environment, name=name):
                    periods = grace_period(self.deployment(environment, name))
                    self.assertEqual(len(periods), 1, periods)
                    self.assertGreater(int(periods[0]), 15 + 30)

    def test_trip_guide_unchanged(self):
        for environment in ENVIRONMENTS:
            with self.subTest(environment=environment):
                deployment = self.deployment(environment, "trip-guide")
                self.assertIsNone(container_lifecycle(deployment, "trip-guide"))
                self.assertNotIn("preStop", deployment)
                self.assertEqual(grace_period(deployment), [])


if __name__ == "__main__":
    unittest.main()
