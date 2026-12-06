import unittest

from scan_interjections import evidence


class InterjectionScanTests(unittest.TestCase):
    def test_waking_groan_flows_into_breathing(self):
        for line in ("あー、はあっ、はぁ", "アッ、ハァー、ハァ"):
            with self.subTest(line=line):
                result = evidence(line, ["小舟が揺れて、吐き気で目が覚めた。"])
                self.assertEqual(result["shape"], "mixed")
                self.assertIn("breath", [kind for _, kind in result["parts"]])
                self.assertIn("吐き気", result["context_cues"])

    def test_nasal_sound_followed_by_yawn(self):
        result = evidence("んっ、ふぁ～", [])
        self.assertEqual(result["shape"], "mixed")
        self.assertIn(["ふぁ", "yawn_or_exhale"], result["parts"])

    def test_speech_after_a_gasp_is_part_of_the_clip(self):
        result = evidence("「はっ、窓が開いた！」", [])
        self.assertEqual(result["shape"], "embedded")

    def test_affirmation_is_not_a_breath(self):
        self.assertEqual(evidence("「はい」", [])["shape"], "short_review")

    def test_spoken_exclamation_followed_by_a_sentence(self):
        for line in ("ありゃ。切符を二枚買ったよ", "あら。机に貝殻がある", "へえ。船はここで曲がるのか"):
            self.assertEqual(evidence(line, [])["shape"], "embedded")


if __name__ == "__main__":
    unittest.main()
