from datetime import datetime
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from neuroos.personal import PersonalStore, next_run
from neuroos.work_store import WorkStore


def local(iso, zone):
    return datetime.fromisoformat(iso).replace(tzinfo=ZoneInfo(zone)).timestamp()


class ScheduleTests(unittest.TestCase):
    def test_weekdays_and_reopened_deep_research(self):
        zone="Asia/Kolkata"
        rule={"time":"09:00","timezone":zone,"days":[0,1,2,3,4]}
        with tempfile.TemporaryDirectory() as tmp:
            personal=PersonalStore(WorkStore(tmp))
            user=personal.save_agent("Analyst","Check dates")
            with patch("neuroos.personal.time.time",return_value=local("2026-12-25T10:00",zone)):
                personal.create_schedule(user["id"],"Research","extra_high",86400,
                                         network_allowed=True,calendar=rule,deep_research=True)
            service=PersonalStore(WorkStore(tmp))
            due=local("2026-12-28T09:00",zone)
            self.assertEqual(service.list()["schedules"][0]["next_run"],due)
            self.assertEqual(service.enqueue_due(due-1),[])
            jobs=service.enqueue_due(due+60)
            self.assertEqual(len(jobs),1)
            self.assertTrue(service.store.get(jobs[0])["deep_research"])
            self.assertEqual(service.list()["schedules"][0]["next_run"],local("2026-12-29T09:00",zone))
            self.assertFalse(service.enqueue_due(due+86400))
            self.assertEqual(len(service.store.list()),1)
            with self.assertRaises(ValueError):
                service.create_schedule(user["id"],"Research","medium",900,deep_research=True)

    def test_daylight_saving_fold_and_gap(self):
        zone="America/New_York"
        sunday={"time":"01:30","timezone":zone,"days":[6]}
        fold=next_run(local("2026-10-31T16:00",zone),86400,sunday)
        self.assertEqual(fold,local("2026-11-01T01:30",zone))
        self.assertEqual(next_run(fold,86400,sunday),local("2026-11-08T01:30",zone))
        gap=next_run(local("2026-03-07T22:00",zone),86400,{**sunday,"time":"02:30"})
        self.assertEqual(gap,local("2026-03-08T03:30",zone))

    def test_invalid_rules(self):
        rule={"time":"12:00","timezone":"UTC","days":[0]}
        for change in [{"time":"25:00"},{"days":[True]},{"days":[1,1]},{"days":[]},{"days":[7]},
                       {"timezone":"Unknown/NoSuchCity"},{"extra":"ignored"}]:
            with self.assertRaises(ValueError):
                next_run(0,900,{**rule,**change})
