import unittest

import pandas as pd

from filter_utils import (
    count_position_token_matches,
    parse_position_tokens,
    position_tokens_mask,
)


class PositionFilterTests(unittest.TestCase):
    def test_parse_position_tokens_splits_commas_and_pipes(self):
        self.assertEqual(
            parse_position_tokens("CEO, cto | Head of Product, ceo"),
            ["ceo", "cto", "head of product"],
        )

    def test_position_tokens_mask_uses_or_logic(self):
        positions = pd.Series(["CEO", "Chief Technology Officer", "Head of Product", "Sales"])

        mask = position_tokens_mask(positions, ["ceo", "head of product"])

        self.assertEqual(mask.tolist(), [True, False, True, False])

    def test_position_tokens_escape_regex_chars(self):
        positions = pd.Series(["C++ Engineer", "C# Developer", "CTO"])

        mask = position_tokens_mask(positions, ["c++", "c#"])
        counts = count_position_token_matches(positions, ["c++", "c#"])

        self.assertEqual(mask.tolist(), [True, True, False])
        self.assertEqual(counts, {"c++": 1, "c#": 1})

    def test_position_tokens_match_localized_titles(self):
        positions = pd.Series(["Geschäftsführer", "Prezes Zarządu", "Sales Manager"])

        mask = position_tokens_mask(positions, ["geschäftsführer", "prezes"])

        self.assertEqual(mask.tolist(), [True, True, False])


if __name__ == "__main__":
    unittest.main()
