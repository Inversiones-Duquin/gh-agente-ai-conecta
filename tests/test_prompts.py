import unittest

from prompts import DEFAULT_SYSTEM_PROMPT, PROMPT_VERSION


class PromptGroundingRulesTests(unittest.TestCase):
    def test_forbids_causal_inferences_without_supporting_metrics(self):
        self.assertIn("NO demuestra menor transaccionalidad", DEFAULT_SYSTEM_PROMPT)
        self.assertIn("cambios en el mix", DEFAULT_SYSTEM_PROMPT)
        self.assertEqual(PROMPT_VERSION, "5.1.3")


if __name__ == "__main__":
    unittest.main()
