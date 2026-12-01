"""Interactive tool discovery and explicit write-approval contracts."""

import json
import os
import subprocess
import sys
import unittest

from ads_mcp.config import ToolsConfig


class NegativeToolMountingTest(unittest.TestCase):
    def mounted(self, path):
        # Different deployments run in separate processes. The legacy mounting
        # code filters module-level subservers destructively, so isolate them.
        env = os.environ.copy()
        env["GOOGLE_ADS_MCP_TOOLS_CONFIG"] = path
        env.pop("GOOGLE_ADS_MCP_OAUTH_CLIENT_ID", None)
        env.pop("GOOGLE_ADS_MCP_OAUTH_CLIENT_SECRET", None)
        env["GOOGLE_ADS_MCP_AUTH_MODE"] = "none"
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import asyncio,json; from ads_mcp.coordinator import mcp; tools=asyncio.run(mcp.list_tools()); print(json.dumps({t.name: {'parameters': t.parameters, 'annotations': t.annotations.model_dump(by_alias=True)} for t in tools}))",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(result.stdout)

    def test_interactive_catalog_keeps_ads_tools_without_portal_tools(self):
        tools = self.mounted("ads_mcp/tools_config.yaml")
        self.assertEqual(
            set(tools),
            {
                "customers_list_accessible_customers",
                "search_search",
                "metadata_get_resource_metadata",
                "negatives_preview_add_negative_keywords",
                "negatives_apply_add_negative_keywords",
                "management_preview_add_keywords",
                "management_preview_set_keyword_status",
                "management_preview_remove_keyword",
                "management_preview_set_campaign_status",
                "management_preview_set_daily_budget",
                "management_apply_approved_change",
                "plans_preview_changes",
                "plans_apply_approved_changes",
            },
        )

    def test_interactive_exposes_explicit_preview_and_write_annotations(
        self,
    ):
        tools = self.mounted("ads_mcp/tools_config.yaml")
        preview = tools["negatives_preview_add_negative_keywords"]
        apply = tools["negatives_apply_add_negative_keywords"]
        self.assertTrue(preview["annotations"]["readOnlyHint"])
        self.assertFalse(apply["annotations"]["readOnlyHint"])
        self.assertFalse(apply["annotations"]["idempotentHint"])
        self.assertEqual(
            apply["parameters"]["properties"]["approved"]["default"], False
        )
        self.assertEqual(
            set(apply["parameters"]["properties"]),
            {"preview_token", "approved"},
        )
        keyword = preview["parameters"]["properties"]["keywords"]["items"]
        self.assertEqual(set(keyword["required"]), {"text", "match_type"})
        self.assertFalse(keyword["additionalProperties"])

    def test_fallback_never_exposes_negative_keyword_writes(self):
        self.assertFalse(ToolsConfig().is_namespace_enabled("negatives"))

    def test_management_catalog_has_only_previews_and_approved_apply(self):
        tools = self.mounted("ads_mcp/tools_config.yaml")
        names = {name for name in tools if name.startswith("management_")}
        self.assertEqual(
            names,
            {
                "management_preview_add_keywords",
                "management_preview_set_keyword_status",
                "management_preview_remove_keyword",
                "management_preview_set_campaign_status",
                "management_preview_set_daily_budget",
                "management_apply_approved_change",
            },
        )
        apply = tools["management_apply_approved_change"]
        self.assertFalse(apply["annotations"]["readOnlyHint"])
        self.assertTrue(apply["annotations"]["destructiveHint"])
        self.assertFalse(
            apply["parameters"]["properties"]["approved"]["default"]
        )
        self.assertEqual(
            set(apply["parameters"]["properties"]),
            {"preview_token", "approved"},
        )
        for name in names - {"management_apply_approved_change"}:
            self.assertTrue(tools[name]["annotations"]["readOnlyHint"])
        self.assertFalse(ToolsConfig().is_namespace_enabled("management"))

    def test_bulk_plans_require_explicit_approval(
        self,
    ):
        tools = self.mounted("ads_mcp/tools_config.yaml")
        self.assertTrue(
            tools["plans_preview_changes"]["annotations"]["readOnlyHint"]
        )
        apply = tools["plans_apply_approved_changes"]
        self.assertFalse(apply["annotations"]["readOnlyHint"])
        self.assertEqual(
            set(apply["parameters"]["properties"]),
            {"preview_token", "approved"},
        )
        self.assertFalse(
            apply["parameters"]["properties"]["approved"]["default"]
        )
        self.assertFalse(ToolsConfig().is_namespace_enabled("plans"))
