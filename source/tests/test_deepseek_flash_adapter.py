"""DeepSeek Flash provider wire contract regressions."""
import unittest
from qwenpaw.providers.openai_provider import OpenAIProvider
from qwenpaw.providers.provider import ModelInfo, agent_thinking_level
from qwenpaw.providers.provider_catalog import PROVIDER_DEEPSEEK

class DeepSeekFlashTests(unittest.TestCase):
    def provider(self, **config):
        return OpenAIProvider(id="deepseek", name="DeepSeek", base_url="https://api.deepseek.com", models=[ModelInfo(id="deepseek-flash", name="Flash", **config)])

    def test_catalog_has_current_flash(self):
        info = PROVIDER_DEEPSEEK.get_model_info("deepseek-flash")
        self.assertIsNotNone(info)
        self.assertEqual(info.name, "DeepSeek V4.1 Flash")
        self.assertTrue(info.supports_image)
        self.assertEqual(info.max_input_length, 1048576)

    def test_disabled_model_thinking_maps_to_wire(self):
        p = self.provider(thinking_enabled=False)
        self.assertEqual(p.get_effective_generate_kwargs("deepseek-flash")["extra_body"]["thinking"], {"type":"disabled"})

    def test_agent_level_overrides_model_without_mutating_it(self):
        p = self.provider(thinking_enabled=False)
        p.generate_kwargs = {"extra_body":{"custom":True,"thinking":{"type":"disabled"}}}
        for level, effort in [("low","low"),("medium","high"),("high","high")]:
            with agent_thinking_level(level):
                actual = p.get_effective_generate_kwargs("deepseek-flash")
            self.assertEqual(actual["extra_body"], {"custom":True,"thinking":{"type":"enabled"}})
            self.assertEqual(actual["reasoning_effort"], effort)
        self.assertEqual(p.generate_kwargs["extra_body"]["thinking"]["type"], "disabled")

    def test_agent_off_disables_thinking(self):
        p = self.provider(thinking_enabled=True, reasoning_effort="max")
        with agent_thinking_level("off"):
            actual = p.get_effective_generate_kwargs("deepseek-flash")
        self.assertEqual(actual["extra_body"]["thinking"], {"type":"disabled"})
        self.assertNotIn("reasoning_effort", actual)

    def test_model_effort_and_unset_default(self):
        self.assertEqual(self.provider().get_effective_generate_kwargs("deepseek-flash"), {})
        self.assertEqual(self.provider(reasoning_effort="max").get_effective_generate_kwargs("deepseek-flash")["reasoning_effort"], "max")

    def test_other_providers_and_models_unchanged(self):
        p = self.provider(thinking_enabled=False)
        p.base_url = "https://example.com/v1"
        self.assertEqual(p.get_effective_generate_kwargs("deepseek-flash"), {})
        p.base_url = "https://api.deepseek.com"
        self.assertEqual(p.get_effective_generate_kwargs("deepseek-chat"), {})

    def test_responses_keeps_its_own_protocol(self):
        p = self.provider(thinking_enabled=False)
        p.chat_model = "OpenAIResponseModel"
        self.assertEqual(p.get_effective_generate_kwargs("deepseek-flash"), {})
        with agent_thinking_level("high"):
            self.assertEqual(p.get_effective_generate_kwargs("deepseek-flash"), {"reasoning":{"effort":"high"}})

    def test_saved_legacy_defaults_upgrade_but_user_overrides_survive(self):
        from qwenpaw.providers.provider_manager_persistence import ProviderManagerPersistenceMixin
        for configured in [False, True]:
            current = PROVIDER_DEEPSEEK.model_copy(deep=True)
            saved = self.provider()
            saved.models = [ModelInfo(id="deepseek-v4-flash", name="Old", max_input_length=131072, max_input_length_configured=configured, supports_image=False, probe_source="documentation", config_overrides=["supports_image"] if configured else [])]
            ProviderManagerPersistenceMixin._restore_builtin_provider(current, saved)
            model = current.get_model_info("deepseek-v4-flash")
            self.assertEqual(model.max_input_length, 131072 if configured else 1048576)
            self.assertEqual(model.supports_image, not configured)
            self.assertEqual(saved.models[0].max_input_length, 131072)

    def test_legacy_flash_alias(self):
        p = self.provider()
        self.assertTrue(p.supports_agent_thinking("deepseek-v4-flash"))

if __name__ == "__main__":
    unittest.main()
