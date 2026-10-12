"""Isolated HTTP/runtime acceptance; no production accounts or workbooks."""
import asyncio
import json
import os
import secrets
import tempfile
from pathlib import Path


async def exercise(root):
    os.environ.update(QWENPAW_WORKING_DIR=str(root / "control"), QWENPAW_SECRET_DIR=str(root / "control-secret"), QWENPAW_DISABLE_KEYRING="true")
    import httpx
    from qwenpaw.hub.control_app import build_runtime_service, create_hub_app
    from qwenpaw.hub.auth import HubAuthService
    from qwenpaw.hub.credentials import TenantCredentialVault
    from qwenpaw.hub.models import RuntimeSpec
    from qwenpaw.hub.resource_assignments import write_json, managed_id

    service=build_runtime_service(root_dir=root)
    vault=TenantCredentialVault(service.registry.database_path,root / "secrets/.vault_key")
    auth=HubAuthService(service.registry.database_path,vault)
    admin=auth.create_user(username="codex-test-admin",password=secrets.token_urlsafe(24),role="admin")
    user=auth.create_user(username="codex-test-employee",password=secrets.token_urlsafe(24),role="user")
    app=create_hub_app(service=service,auth_service=auth,root_dir=root)
    headers={"Authorization":"Bearer "+auth.create_token(admin)}
    employee={"Authorization":"Bearer "+auth.create_token(user)}
    admin_record=service.create(RuntimeSpec(runtime_id="test-admin",tenant_id="personal-"+admin.user_id,owner_user_id=admin.user_id))
    workspace=admin_record.working_dir / "workspaces/demo"
    write_json(workspace / "agent.json",{"id":"demo","name":"测试智能体","backend":"qwenpaw","workspace_dir":str(workspace),"channels":{"telegram":{"enabled":True,"bot_token":"fixture-only"}}})
    write_json(admin_record.working_dir / "config.json",{"agents":{"profiles":{"demo":{"workspace_dir":str(workspace),"enabled":True}}}})
    skill=admin_record.working_dir / "skill_pool/demo-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Test-only skill\n---\nSay hello.")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
        try:
            response=await client.get("/api/agents",headers=employee)
            assert response.status_code==200 and response.json()["agents"]==[],response.text
            for method,path in [("POST","/api/agents"),("POST","/api/skills/pool/import"),("PUT","/api/hub/credentials"),("POST","/api/hub/runtimes"),("GET","/api/hub/admin/users/"+user.user_id+"/resources")]:
                response=await client.request(method,path,headers=employee,json={})
                assert response.status_code==403,(path,response.status_code,response.text)
            # The lifecycle guard must prepare an empty runtime even when start
            # did not pass through the ordinary request proxy.
            record=service.create(RuntimeSpec(runtime_id="test-user",tenant_id="personal-"+user.user_id,owner_user_id=user.user_id,metadata={"hub_default":True}))
            record=await service.execute("start",record.runtime_id)
            assert json.loads((record.working_dir / "config.json").read_text())["agents"]["profiles"]=={}
            body={"agents":["test-admin:demo"],"skills":["test-admin:demo-skill"],"revision":0}
            response=await client.put("/api/hub/admin/users/"+user.user_id+"/resources",headers=headers,json=body)
            assert response.status_code==200,response.text
            aid=managed_id("test-admin:demo")
            scoped={**employee,"X-Agent-Id":aid}
            responses=await asyncio.gather(*[client.get("/api/chats",headers=scoped) for _ in range(3)])
            assert all(r.status_code==200 for r in responses),[(r.status_code,r.text[:300]) for r in responses]
            response=await client.get("/api/agents/"+aid+"/skills",headers=scoped)
            assert response.status_code==200,response.text
            assert "demo-skill" in response.text,response.text
            response=await client.post("/api/console/chat",headers={**employee,"X-Agent-Id":"default"},json={})
            assert response.status_code==403,response.text
            body.update(agents=[],skills=[],revision=1)
            response=await client.put("/api/hub/admin/users/"+user.user_id+"/resources",headers=headers,json=body)
            assert response.status_code==200,response.text
            response=await client.get("/api/agents",headers=employee)
            assert response.json()["agents"]==[],response.text
            print("PASS isolated Hub HTTP permissions, empty startup, native grant, parallel requests, Skill load and revocation",flush=True)
        except BaseException:
            for record in service.list():
                if record.log_file.exists():print(record.runtime_id,record.log_file.read_text(errors="replace")[-12000:],flush=True)
            raise
        finally:
            for current in service.list():
                if current.state.value in {"running", "starting"}:
                    await service.execute("stop", current.runtime_id)
            service.close()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="hub-resources-test-",dir="/tmp") as directory:
        asyncio.run(exercise(Path(directory)))
