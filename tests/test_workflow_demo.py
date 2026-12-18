from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright

from personaqa.workbench.project import BrowserRecorder
from personaqa.workbench.workflow_demo import DEMO_WORKFLOW, workflow_demo


class WorkflowDemoTest(unittest.TestCase):
    def execute(self, fault):
        failures = []
        with TemporaryDirectory() as temp, workflow_demo(fault) as origin, sync_playwright() as playwright, ExitStack() as stack:
            browser = playwright.chromium.launch(headless=True)
            stack.callback(browser.close)
            roles = {}
            for role in DEMO_WORKFLOW["roles"]:
                context = browser.new_context(service_workers="block", accept_downloads=False)
                stack.callback(context.close)
                page = context.new_page()
                roles[role["id"]] = (page, BrowserRecorder(page, origin, Path(temp)))
            for number, step in enumerate(DEMO_WORKFLOW["steps"], 1):
                page, guard = roles[step["role"]]
                action = step["action"]
                if action == "navigate":
                    page.goto(origin + step["target"])
                    self.assertEqual(page.url, origin + "/home")
                elif action == "reload":
                    page.reload()
                elif action == "fill":
                    with guard.mutations():
                        page.locator(step["target"]).fill(step["value"])
                elif action == "choose":
                    with guard.mutations():
                        page.locator(step["allowed"][0]["target"]).click()
                elif action == "expect_text":
                    if not page.get_by_text(step["value"], exact=True).is_visible():
                        failures.append(number)
                else:
                    self.fail(f"Unexpected step: {action}")
            sessions = [page.context.cookies(origin) for page, _ in roles.values()]
            self.assertTrue(all(len(cookies) == 1 and cookies[0]["name"] == "pq-demo-session" for cookies in sessions))
            self.assertEqual(len({cookies[0]["value"] for cookies in sessions}), 3)
            self.assertTrue(all(guard.blocked_count == 0 for _, guard in roles.values()))
        return failures

    def test_fictional_approval_flow_three_browser_roles(self):
        self.assertEqual(self.execute(False), [])

    def test_lost_approval_is_detected_by_observer_and_requester(self):
        self.assertEqual(self.execute(True), [15, 16, 18])


if __name__ == "__main__":
    unittest.main()
