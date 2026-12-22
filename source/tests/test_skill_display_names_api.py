"""Real Skill Pool import/edit/refresh boundaries with a stub only at the model."""
import io
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import AsyncMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qwenpaw import constant
from qwenpaw.app.routers.skills import router
from qwenpaw.agents.skill_system import SkillPoolService
from qwenpaw.hub.resource_permissions import authorize_user_request, ResourceDenied

class DisplayNameApiTest(unittest.TestCase):
    def test_import_manual_name_and_refresh_keep_identity_and_tags(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(constant, "WORKING_DIR", Path(folder)), patch("qwenpaw.agents.skill_system.display_names.translate_text", new_callable=AsyncMock, return_value="发票核对") as model:
            SkillPoolService()
            app = FastAPI(); app.include_router(router)
            with TestClient(app) as client:
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as z:
                    z.writestr("invoice-helper/SKILL.md", "---\nname: invoice-helper\ndescription: Review invoices\n---\nRead invoices.\n")
                response=client.post("/skills/pool/upload-zip", files={"file": ("demo.zip",data.getvalue(),"application/zip")})
                self.assertEqual(response.status_code,200,response.text)
                def item(): return next(x for x in client.get("/skills/pool").json() if x["name"]=="invoice-helper")
                self.assertEqual(item()["display_name"],"发票核对")
                self.assertEqual(item()["tags"],["自定义"])
                before=(Path(folder)/"skill_pool/invoice-helper/SKILL.md").read_bytes()
                response=client.put("/skills/display-name/invoice-helper",json={"display_name":"我的发票核对"})
                self.assertEqual(response.status_code,200,response.text)
                response=client.post("/skills/pool/refresh")
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(item()["display_name"],"我的发票核对")
                self.assertEqual(client.post("/skills/translate-name/invoice-helper").json()["display_name"],"我的发票核对")
                self.assertEqual(model.await_count,1)
                self.assertEqual((Path(folder)/"skill_pool/invoice-helper/SKILL.md").read_bytes(),before)
                self.assertEqual(client.put("/skills/display-name/invoice-helper",json={"display_name":""}).status_code,422)

    def test_employee_cannot_edit_or_translate_labels(self):
        for method,path in [("PUT","skills/display-name/docx"),("POST","skills/translate-name/docx")]:
            with self.assertRaises(ResourceDenied):
                authorize_user_request(method,path,"assistant",["assistant"])
