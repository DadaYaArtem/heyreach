import unittest
from unittest.mock import patch

from list_and_campaign_creation import get_campaign_stats, get_campaign_status


class CampaignApiHelperTests(unittest.TestCase):
    def test_get_campaign_status_reads_first_item_payload(self):
        with patch(
            "list_and_campaign_creation._get",
            return_value={
                "totalCount": 1,
                "items": [
                    {
                        "id": 42,
                        "name": "Test",
                        "status": "ACTIVE",
                        "progressStats": {"totalUsers": 10},
                    }
                ],
            },
        ):
            status = get_campaign_status(42)

        self.assertEqual(status["campaign_id"], 42)
        self.assertEqual(status["status"], "ACTIVE")
        self.assertEqual(status["progressStats"], {"totalUsers": 10})

    def test_get_campaign_stats_extracts_known_metric_keys(self):
        with patch(
            "list_and_campaign_creation._get",
            return_value={
                "items": [
                    {
                        "id": 42,
                        "status": "ACTIVE",
                        "sentCount": 9,
                        "acceptedCount": 3,
                        "repliedCount": 1,
                        "progressStats": {"totalUsersPending": 2},
                    }
                ]
            },
        ):
            stats = get_campaign_stats(42)

        self.assertEqual(stats["status"], "ACTIVE")
        self.assertEqual(stats["sent_count"], 9)
        self.assertEqual(stats["accepted_count"], 3)
        self.assertEqual(stats["replied_count"], 1)
        self.assertEqual(stats["progressStats"], {"totalUsersPending": 2})


if __name__ == "__main__":
    unittest.main()
