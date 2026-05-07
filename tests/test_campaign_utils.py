import unittest

import pandas as pd

from campaign_utils import filter_conversations_by_snapshot, validate_sequence_fallbacks


class CampaignUtilsTests(unittest.TestCase):
    def test_validate_sequence_fallbacks_requires_fallback_for_first_name(self):
        errors = validate_sequence_fallbacks({"msg1": "Hi {FIRST_NAME}", "msg1_fb": ""})

        self.assertEqual(errors, ["msg1_fb is required when msg1 contains {FIRST_NAME}"])

    def test_filter_conversations_by_snapshot(self):
        df = pd.DataFrame(
            [
                {
                    "country_code": "DE",
                    "lead_position": "ceo",
                    "lead_location": "Berlin",
                    "last_message_at": "2026-05-07T10:00:00",
                },
                {
                    "country_code": "US",
                    "lead_position": "cto",
                    "lead_location": "New York",
                    "last_message_at": "2026-05-07T10:00:00",
                },
            ]
        )

        filtered = filter_conversations_by_snapshot(
            df,
            {
                "countries": ["DE"],
                "position_tokens": ["ceo"],
                "date_range": ["2026-05-07", "2026-05-07"],
            },
        )

        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered.iloc[0]["country_code"], "DE")


if __name__ == "__main__":
    unittest.main()
