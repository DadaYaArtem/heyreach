import tempfile
import unittest
import gc
from pathlib import Path

from db import (
    get_campaigns,
    get_conversations,
    get_last_synced_at,
    get_recent_campaign_lead_urls,
    get_sequence_template,
    get_sequence_templates,
    init_db,
    record_campaign_leads,
    record_campaign_run,
    save_sequence_template,
    update_campaign_stats,
    update_sync_state,
    upsert_conversations,
)


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "leads.db"

    def tearDown(self):
        gc.collect()
        self.tmpdir.cleanup()

    def test_upsert_and_filter_conversations(self):
        init_db(self.db_path)

        inserted = upsert_conversations(
            [
                {
                    "conversation_id": "c1",
                    "sender_id": 1,
                    "sender_name": "A",
                    "lead_first_name": "Jane",
                    "lead_position": "CEO",
                    "last_message_at": "2026-05-01T10:00:00",
                    "country_code": "US",
                },
                {
                    "conversation_id": "c2",
                    "sender_id": 2,
                    "sender_name": "B",
                    "lead_first_name": "John",
                    "lead_position": "CTO",
                    "last_message_at": "2026-05-02T10:00:00",
                    "country_code": "DE",
                },
            ],
            self.db_path,
        )

        df = get_conversations({"sender_ids": [2]}, self.db_path)

        self.assertEqual(inserted, 2)
        self.assertEqual(df["conversation_id"].tolist(), ["c2"])

    def test_upsert_preserves_normalized_fields_when_raw_row_is_refetched(self):
        upsert_conversations(
            [
                {
                    "conversation_id": "c1",
                    "sender_id": 1,
                    "sender_name": "A",
                    "lead_location": "Berlin",
                    "country_code": "DE",
                    "normalized_at": "2026-05-01T10:00:00",
                }
            ],
            self.db_path,
        )

        upsert_conversations(
            [
                {
                    "conversation_id": "c1",
                    "sender_id": 1,
                    "sender_name": "A",
                    "lead_location": "Berlin",
                    "last_message_at": "2026-05-02T10:00:00",
                }
            ],
            self.db_path,
        )

        df = get_conversations({}, self.db_path)

        self.assertEqual(df.loc[0, "country_code"], "DE")
        self.assertEqual(df.loc[0, "last_message_at"], "2026-05-02T10:00:00")

    def test_sync_state_keeps_latest_seen_message(self):
        update_sync_state(1, "A", "2026-05-03T10:00:00", "2026-05-03T09:00:00", self.db_path)
        update_sync_state(1, "A", "2026-05-04T10:00:00", "2026-05-02T09:00:00", self.db_path)

        self.assertEqual(get_last_synced_at(1, self.db_path), "2026-05-03T09:00:00")

    def test_record_campaign_run_and_update_stats(self):
        record_campaign_run(
            {
                "campaignId": 101,
                "listId": 202,
                "campaignName": "Energy DACH",
                "listName": "Energy List",
                "leadsCount": 10,
                "createdAt": "2026-05-07T12:00:00",
            },
            {"countries": ["DE"], "position_tokens": ["ceo"]},
            {"msg1": "Hi", "msg2": "", "msg3": ""},
            [1, 2],
            db_path=self.db_path,
        )

        update_campaign_stats(
            101,
            "ACTIVE",
            {
                "sent_count": 9,
                "accepted_count": 3,
                "replied_count": 1,
                "progressStats": {
                    "totalUsers": 10,
                    "totalUsersInProgress": 4,
                    "totalUsersPending": 2,
                    "totalUsersFinished": 3,
                    "totalUsersFailed": 1,
                },
            },
            {"status": "ACTIVE"},
            self.db_path,
        )

        df = get_campaigns(self.db_path)

        self.assertEqual(df.loc[0, "campaign_id"], 101)
        self.assertEqual(df.loc[0, "status"], "ACTIVE")
        self.assertEqual(df.loc[0, "accepted_count"], 3)
        self.assertIn('"countries": ["DE"]', df.loc[0, "filters_snapshot"])

    def test_sequence_templates_roundtrip(self):
        save_sequence_template(
            "energy",
            {"msg1": "Hi {FIRST_NAME}", "msg1_fb": "Hi there", "msg2": "Ping"},
            self.db_path,
        )

        template = get_sequence_template("energy", self.db_path)
        templates = get_sequence_templates(self.db_path)

        self.assertEqual(template["msg1_fb"], "Hi there")
        self.assertEqual(templates["name"].tolist(), ["energy"])

    def test_recent_campaign_lead_urls_respects_window(self):
        record_campaign_leads(1, ["https://www.linkedin.com/in/a/"], "2026-05-07T12:00:00", self.db_path)
        record_campaign_leads(2, ["https://www.linkedin.com/in/b/"], "2020-01-01T12:00:00", self.db_path)

        urls = get_recent_campaign_lead_urls(365, self.db_path)

        self.assertIn("https://www.linkedin.com/in/a/", urls)
        self.assertNotIn("https://www.linkedin.com/in/b/", urls)


if __name__ == "__main__":
    unittest.main()
