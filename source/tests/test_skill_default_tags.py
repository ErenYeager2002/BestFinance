"""Default labels and editable labels through the Skill Pool API."""
from pathlib import Path
import io
import zipfile

import tempfile
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from qwenpaw import constant
from qwenpaw.app.routers.skills import router
from qwenpaw.agents.skill_system import SkillPoolService


class SkillDefaultTagsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="bestfinance-tags-")
        self.addCleanup(self.directory.cleanup)
        self.working = patch.object(constant, "WORKING_DIR", Path(self.directory.name))
        self.working.start()
        self.addCleanup(self.working.stop)
        SkillPoolService()
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_zip_import_defaults_and_tag_edits_survive_refresh(self):
        client = self.client
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("label-demo/SKILL.md", "---\nname: label-demo\ndescription: Label example\n---\nRead a document.\n")
        response = client.post("/skills/pool/upload-zip", files={"file": ("demo.zip", data.getvalue(), "application/zip")})
        assert response.status_code == 200, response.text
        skills = {item["name"]: item for item in client.get("/skills/pool").json()}
        assert skills["label-demo"]["tags"] == ["自定义"]
        assert skills["docx"]["tags"] == ["办公文档"]
        for tags in (["我修改的标签"], []):
            response = client.put("/skills/pool/label-demo/tags", json=tags)
            assert response.status_code == 200, response.text
            response = client.post("/skills/pool/refresh")
            assert response.status_code == 200, response.text
            skills = {item["name"]: item for item in client.get("/skills/pool").json()}
            assert skills["label-demo"]["tags"] == tags
