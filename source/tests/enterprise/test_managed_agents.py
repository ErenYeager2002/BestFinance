# Enterprise agent configuration contracts through authenticated Hub HTTP.
from __future__ import annotations

import unittest
import json

import test_permissions as fixtures


class ManagedAgentApiTests(unittest.TestCase):
    setUp = fixtures.PermissionApiTests.setUp
    tearDown = fixtures.PermissionApiTests.tearDown
    headers = fixtures.PermissionApiTests.headers



    def test_mcp_snapshot_policy_persists_and_rejects_stale_or_revoked_edits(self):
        admin, employee = self.headers(self.admin), self.headers(self.employee)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id":"mcp-template","revision":0,"configuration":{"name":"MCP agent"}
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision":0,"agents":[{"id":"mcp-agent","template_id":"mcp-template","version":template["version"]}]
        })
        grants = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        self.client.put(grants,headers=admin,json={"revision":0,"configuration":{"runtime":["mcp"]}})
        url="/api/hub/me/agents/mcp-agent/configuration"
        response=self.client.get(url,headers=employee)
        self.assertEqual(response.status_code,200,response.text)
        first=response.json()
        self.assertEqual(set(first["fields"]),{"mcp"})
        body={"revision":first["revision"],"version":first["version"],"fields":{"mcp":{"clients":{
            "example":{"name":"Example","command":"echo","args":["test"],"enabled":False,"tools":["allowed-tool"]}
        }}},"mcp_access":{"example":{"default_effect":"deny","client_overrides":[],"tool_defaults":[{"tool_name":"allowed-tool","effect":"allow"}],"tool_overrides":[]}}}
        saved=self.client.patch(url,headers=employee,json=body)
        self.assertEqual(saved.status_code,200,saved.text)
        data=saved.json()
        self.assertEqual(data["fields"]["mcp"]["clients"]["example"]["tools"],["allowed-tool"])
        self.assertEqual(data["mcp_access"]["example"]["tool_defaults"],[{"tool_name":"allowed-tool","effect":"allow"}])
        self.assertEqual(self.client.patch(url,headers=employee,json=body).status_code,409)
        from qwenpaw.hub.managed_agents import ManagedAgents
        # A fresh service reads the persisted configuration, including the policy.
        reread=ManagedAgents(self.app.state.managed_agents.documents).personal_configuration(
            self.employee.user_id,"mcp-agent",__import__("qwenpaw.hub.permissions",fromlist=["ConfigurationGrants"]).ConfigurationGrants(runtime={"mcp"}))
        self.assertEqual(reread["mcp_access"],data["mcp_access"])
        self.client.put(grants,headers=admin,json={"revision":1,"configuration":{}})
        self.assertEqual(self.client.patch(url,headers=employee,json={**body,"revision":data["revision"]}).status_code,403)

    def test_running_grant_saves_actual_tool_approval_level(self):
        admin, employee = self.headers(self.admin), self.headers(self.employee)
        template=self.client.post("/api/hub/admin/agent-templates",headers=admin,json={
            "id":"running-template","revision":0,"configuration":{"name":"Running","approval_level":"STRICT"}
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents",headers=admin,json={
            "revision":0,"agents":[{"id":"running-agent","template_id":"running-template","version":template["version"]}]
        })
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions",headers=admin,json={
            "revision":0,"configuration":{"runtime":["running"]}})
        url="/api/hub/me/agents/running-agent/configuration"
        first=self.client.get(url,headers=employee).json()
        self.assertEqual(first["fields"]["approval_level"],"STRICT")
        saved=self.client.patch(url,headers=employee,json={"revision":first["revision"],"version":first["version"],"fields":{"approval_level":"OFF"}})
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(saved.json()["fields"]["approval_level"],"OFF")

    def test_loop_grant_only_edits_loop_and_survives_template_updates(self):
        admin, employee = self.headers(self.admin), self.headers(self.employee)
        publication = {"id": "loop-template", "revision": 0, "configuration": {
            "name": "Loop agent", "running": {"max_iters": 31, "loop": {"goal": {"max_iterations": 7}}},
        }}
        created = self.client.post("/api/hub/admin/agent-templates", headers=admin, json=publication)
        self.assertEqual(created.status_code, 201, created.text)
        version = created.json()["version"]
        assignments = f"/api/hub/admin/users/{self.employee.user_id}/agents"
        assignment = {"id": "existing", "template_id": "loop-template", "version": version}
        self.assertEqual(self.client.put(assignments, headers=admin,
            json={"revision": 0, "agents": [assignment]}).status_code, 200)
        permissions = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        self.assertEqual(self.client.put(permissions, headers=admin,
            json={"revision": 0, "configuration": {"runtime": ["loops"]}}).status_code, 200)
        endpoint = "/api/hub/me/agents/existing/configuration"
        own = self.client.get(endpoint, headers=employee)
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(set(own.json()["fields"]), {"loop"})
        self.assertEqual(own.json()["fields"]["loop"]["goal"]["max_iterations"], 7)
        loop = own.json()["fields"]["loop"]
        loop["goal"]["max_iterations"] = 12
        saved = self.client.patch(endpoint, headers=employee,
            json={"revision": 0, "version": version, "fields": {"loop": loop}})
        self.assertEqual(saved.status_code, 200, saved.text)
        forbidden = self.client.patch(endpoint, headers=employee,
            json={"revision": 1, "version": version, "fields": {"running": {"max_iters": 1}}})
        self.assertEqual(forbidden.status_code, 403)
        from qwenpaw.hub.models import RuntimeSpec
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher
        runtime = self.service.create(RuntimeSpec(runtime_id="loop-runtime", tenant_id="loop-runtime",
            owner_user_id=self.employee.user_id))
        publisher = RuntimePolicyPublisher(self.service.root_dir / "enterprise" / "runtimes",
            self.app.state.permission_store, self.app.state.managed_agents,
            self.app.state.managed_skill_pool, self.app.state.managed_models)
        def published():
            return json.loads(publisher.publish(runtime, self.employee, "limited").read_text())["agents"]["existing"]
        first = published()
        self.assertEqual(first["running"]["max_iters"], 31)
        self.assertEqual(first["running"]["loop"]["goal"]["max_iterations"], 12)
        publication.update(revision=1, configuration={"name": "Loop agent v2",
            "running": {"max_iters": 55, "loop": {"goal": {"max_iterations": 9}}}})
        upgraded = self.client.post("/api/hub/admin/agent-templates", headers=admin, json=publication)
        self.assertEqual(upgraded.status_code, 201, upgraded.text)
        assignment["version"] = upgraded.json()["version"]
        self.assertEqual(self.client.put(assignments, headers=admin,
            json={"revision": 1, "agents": [assignment]}).status_code, 200)
        after = published()
        self.assertEqual(after["running"]["max_iters"], 55)
        self.assertEqual(after["running"]["loop"]["goal"]["max_iterations"], 12)
        self.client.put(permissions, headers=admin, json={"revision": 1, "configuration": {}})
        denied = self.client.patch(endpoint, headers=employee,
            json={"revision": 1, "version": assignment["version"], "fields": {"loop": loop}})
        self.assertEqual(denied.status_code, 403)

    def test_existing_dotted_agent_id_can_remain_assigned_and_default(self):
        admin = self.headers(self.admin)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Finance"},
        }).json()
        response = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "QwenPaw_QA_Agent_0.2",
            "agents": [{"id": "QwenPaw_QA_Agent_0.2", "template_id": "finance", "version": template["version"]}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        own = self.client.get("/api/hub/me/agents", headers=self.headers(self.employee)).json()
        self.assertEqual(own["default_agent_id"], "QwenPaw_QA_Agent_0.2")
        self.assertEqual(own["agents"][0]["id"], "QwenPaw_QA_Agent_0.2")

    def test_templates_assign_independent_instances_and_configurable_default(self):
        admin = self.headers(self.admin)
        for template_id, name in [("finance-assistant", "Finance assistant"), ("coding-assistant", "Coding assistant")]:
            created = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
                "id": template_id, "revision": 0,
                "configuration": {"name": name, "backend": "qwenpaw", "description": "Administrator configured"},
            })
            self.assertEqual(created.status_code, 201, created.text)
        templates = self.client.get("/api/hub/admin/agent-templates", headers=admin).json()["items"]
        versions = {item["id"]: item["version"] for item in templates}
        assigned = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "agents": [
                {"id": "default", "template_id": "finance-assistant", "version": versions["finance-assistant"]},
                {"id": "existing-chat-agent", "template_id": "coding-assistant", "version": versions["coding-assistant"]},
            ],
        })
        self.assertEqual(assigned.status_code, 200, assigned.text)
        updated = self.client.put("/api/hub/admin/default-agent", headers=admin,
                                  json={"revision": 0, "template_id": "finance-assistant"})
        self.assertEqual(updated.status_code, 200, updated.text)
        own = self.client.get("/api/hub/me/agents", headers=self.headers(self.employee)).json()
        self.assertEqual(own["default_agent_id"], "default")
        self.assertEqual({item["id"] for item in own["agents"]}, {"default", "existing-chat-agent"})
        self.assertTrue(all("configuration" not in item for item in own["agents"]))
        peer = self.client.get("/api/hub/me/agents", headers=self.headers(self.peer)).json()
        self.assertEqual(peer["agents"], [])
        self.assertIsNone(peer["default_agent_id"])
        updated = self.client.put("/api/hub/admin/default-agent", headers=admin,
                                  json={"revision": 1, "template_id": "coding-assistant"})
        self.assertEqual(updated.status_code, 200, updated.text)
        own = self.client.get("/api/hub/me/agents", headers=self.headers(self.employee)).json()
        self.assertEqual(own["default_agent_id"], "existing-chat-agent")
        forbidden = self.client.post("/api/hub/admin/agent-templates", headers=self.headers(self.employee), json={
            "id": "escape", "revision": 0, "configuration": {"name": "Employee template"},
        })
        self.assertEqual(forbidden.status_code, 403)



    def test_personal_config_grants_limit_fields_and_revocation_uses_existing_token(self):
        admin = self.headers(self.admin)
        employee = self.headers(self.employee)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance-assistant", "revision": 0,
            "configuration": {"name": "Original name", "description": "Shared description", "backend": "qwenpaw"},
        }).json()
        endpoint = f"/api/hub/admin/users/{self.employee.user_id}/agents"
        assignment = {"id": "default", "template_id": "finance-assistant", "version": template["version"]}
        assigned = self.client.put(endpoint, headers=admin, json={"revision": 0, "agents": [assignment], "default_agent_id": "default"})
        self.assertEqual(assigned.status_code, 200)
        config_url = "/api/hub/me/agents/default/configuration"
        denied = self.client.get(config_url, headers=employee)
        self.assertEqual(denied.status_code, 403, denied.text)
        permission_url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        self.client.put(permission_url, headers=admin, json={"revision": 0, "configuration": {"agents": ["name"]}})
        own = self.client.get(config_url, headers=employee)
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()["fields"], {"name": "Original name"})
        changed = self.client.patch(config_url, headers=employee, json={
            "revision": 0, "version": template["version"], "fields": {"name": "Personal name"},
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        own_agents = self.client.get("/api/hub/me/agents", headers=employee).json()["agents"]
        self.assertEqual(own_agents[0]["name"], "Personal name")
        bad_field = self.client.patch(config_url, headers=employee, json={
            "revision": 1, "version": template["version"], "fields": {"description": "Unauthorised edit"},
        })
        self.assertEqual(bad_field.status_code, 403)
        stale = self.client.patch(config_url, headers=employee, json={
            "revision": 0, "version": template["version"], "fields": {"name": "Stale name"},
        })
        self.assertEqual(stale.status_code, 409)
        self.client.put(permission_url, headers=admin, json={"revision": 1, "configuration": {}})
        revoked = self.client.patch(config_url, headers=employee, json={
            "revision": 1, "version": template["version"], "fields": {"name": "After revoke"},
        })
        self.assertEqual(revoked.status_code, 403)
        peer = self.client.get(config_url, headers=self.headers(self.peer))
        self.assertEqual(peer.status_code, 404)
        assigned_view = self.client.get(endpoint, headers=admin).json()
        self.assertEqual(assigned_view["agents"][0]["id"], "default")



    def test_template_upgrade_preserves_personal_values_and_subsequent_edits(self):
        admin = self.headers(self.admin)
        employee = self.headers(self.employee)
        publication = {"id": "finance-assistant", "revision": 0, "configuration": {"name": "Shared v1", "description": "Description v1"}}
        first = self.client.post("/api/hub/admin/agent-templates", headers=admin, json=publication).json()
        assignment_url = f"/api/hub/admin/users/{self.employee.user_id}/agents"
        assignment = {"id": "default", "template_id": "finance-assistant", "version": first["version"]}
        self.client.put(assignment_url, headers=admin, json={"revision": 0, "agents": [assignment]})
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin,
                        json={"revision": 0, "configuration": {"agents": ["name", "description"]}})
        config_url = "/api/hub/me/agents/default/configuration"
        self.client.patch(config_url, headers=employee,
                          json={"revision": 0, "version": first["version"], "fields": {"name": "Personal name"}})
        publication.update(revision=1, configuration={"name": "Shared v2", "description": "Description v2"})
        second = self.client.post("/api/hub/admin/agent-templates", headers=admin, json=publication).json()
        assignment["version"] = second["version"]
        changed = self.client.put(assignment_url, headers=admin, json={"revision": 1, "agents": [assignment]})
        self.assertEqual(changed.status_code, 200, changed.text)
        own = self.client.get(config_url, headers=employee).json()
        self.assertEqual(own["fields"], {"name": "Personal name", "description": "Description v2"})
        edited = self.client.patch(config_url, headers=employee, json={
            "revision": own["revision"], "version": second["version"], "fields": {"description": "Personal description"},
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["fields"], {"name": "Personal name", "description": "Personal description"})


    def test_removal_then_reassignment_cannot_reuse_incompatible_personal_backend_settings(self):
        admin = self.headers(self.admin)
        employee = self.headers(self.employee)
        first = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "native", "revision": 0, "configuration": {"name": "Native", "backend": "qwenpaw"},
        }).json()
        second = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "external", "revision": 0, "configuration": {"name": "External", "backend": "codex"},
        }).json()
        url = f"/api/hub/admin/users/{self.employee.user_id}/agents"
        initial = {"id": "default", "template_id": "native", "version": first["version"]}
        self.client.put(url, headers=admin, json={"revision": 0, "agents": [initial]})
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin,
                        json={"revision": 0, "configuration": {"agents": ["backend_settings"]}})
        edited = self.client.patch("/api/hub/me/agents/default/configuration", headers=employee, json={
            "revision": 0, "version": first["version"], "fields": {"backend_settings": {"fixture": "personal"}},
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        removed = self.client.put(url, headers=admin, json={"revision": 1, "agents": []})
        self.assertEqual(removed.status_code, 200, removed.text)
        changed = self.client.put(url, headers=admin, json={"revision": 2, "agents": [
            {"id": "default", "template_id": "external", "version": second["version"]},
        ]})
        self.assertEqual(changed.status_code, 422, changed.text)
        restored = self.client.put(url, headers=admin, json={"revision": 2, "agents": [initial]})
        self.assertEqual(restored.status_code, 200, restored.text)
        own = self.client.get("/api/hub/me/agents/default/configuration", headers=employee)
        self.assertEqual(own.json()["fields"]["backend_settings"], {"fixture": "personal"})

    def test_model_selection_grant_allows_only_assigned_managed_models(self):
        admin = self.headers(self.admin)
        employee = self.headers(self.employee)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Finance"},
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "default",
            "agents": [{"id": "default", "template_id": "finance", "version": template["version"]}],
        })
        self.client.post("/api/hub/admin/model-connections", headers=admin, json={
            "id": "api", "revision": 0, "name": "API", "protocol": "chat",
            "base_url": "https://provider.example.invalid/v1", "api_key": "test-central-secret",
        })
        self.client.post("/api/hub/admin/models", headers=admin, json={
            "id": "finance-model", "revision": 0, "name": "Finance", "connection_id": "api",
            "upstream_model": "assigned-upstream", "user_ids": [self.employee.user_id],
        })
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin, json={
            "revision": 0, "configuration": {"models": ["selection"]},
        })
        url = "/api/hub/me/agents/default/configuration"
        current = self.client.get(url, headers=employee)
        self.assertEqual(current.status_code, 200, current.text)
        self.assertIn("active_model", current.json()["fields"])
        selected = self.client.patch(url, headers=employee, json={
            "revision": 0, "version": template["version"],
            "fields": {"active_model": {"provider_id": "managed-finance-model", "model": "finance-model"}},
        })
        self.assertEqual(selected.status_code, 200, selected.text)
        for slot in ({"provider_id": "managed-unassigned", "model": "unassigned"},
                     {"provider_id": "openai", "model": "assigned-upstream"}):
            denied = self.client.patch(url, headers=employee, json={
                "revision": 1, "version": template["version"], "fields": {"active_model": slot},
            })
            self.assertEqual(denied.status_code, 422, denied.text)
        self.assertEqual(self.client.get(url, headers=employee).json()["fields"]["active_model"]["model"], "finance-model")


    def test_runtime_agent_save_uses_owner_bound_token_grants_and_source_revision(self):
        from qwenpaw.hub.models import RuntimeSpec

        admin = self.headers(self.admin)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Original"},
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "agents": [{"id": "existing", "template_id": "finance", "version": template["version"]}],
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="agent-save", tenant_id="agent-save", owner_user_id=self.employee.user_id))
        self.app.state.runtime_policy.publish(runtime, self.employee, "isolated-gateway")
        token = self.app.state.managed_models.vault.get_runtime_secret(tenant_id=runtime.tenant_id, runtime_id=runtime.runtime_id, name="BESTFINANCE_CONFIGURATION_TOKEN")
        internal = {"Authorization": "Bearer " + token, "X-BestFinance-Runtime-Id": runtime.runtime_id}
        url = "/api/hub/runtime/agents/existing/configuration"
        body = {"revision": 0, "version": template["version"], "fields": {"name": "Personal name"}}
        self.assertEqual(self.client.patch(url, headers=internal, json=body).status_code, 403)
        grants = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        self.client.put(grants, headers=admin, json={"revision": 0, "configuration": {"agents": ["name"]}})
        saved = self.client.patch(url, headers=internal, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["fields"], {"name": "Personal name"})
        self.assertEqual(self.client.patch(url, headers=internal, json=body).status_code, 409)
        bad = {**internal, "Authorization": "Bearer incorrect"}
        self.assertEqual(self.client.patch(url, headers=bad, json=body).status_code, 401)
        self.assertEqual(self.client.patch("/api/hub/runtime/agents/unassigned/configuration", headers=internal, json=body).status_code, 404)
        self.client.put(grants, headers=admin, json={"revision": 1, "configuration": {}})
        self.assertEqual(self.client.patch(url, headers=internal, json={**body, "revision": 1}).status_code, 403)

    def test_only_administrator_can_read_template_configuration_and_versions(self):
        admin = self.headers(self.admin)
        published = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Finance", "description": "Editable template"},
        }).json()
        url = "/api/hub/admin/agent-templates/finance"
        response = self.client.get(url, headers=admin)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["configuration"]["description"], "Editable template")
        self.assertEqual(response.json()["versions"], [published["version"]])
        self.assertEqual(self.client.get(url, headers=self.headers(self.employee)).status_code, 403)
        self.assertEqual(self.client.get(url + "?version=unknown", headers=admin).status_code, 404)

if __name__ == "__main__":
    unittest.main()
