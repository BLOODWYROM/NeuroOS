import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from neuroos.cloud_model import ProviderGateway
from neuroos.quota import ModelBudget, QuotaExceeded
from neuroos.work_runtime import WorkRuntime, OllamaGateway
from neuroos.work_store import WorkStore
from neuroos_tests.test_cloud_model import Transport
from neuroos_tests.test_work import ScriptedModel


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = WorkStore(self.tmp.name)

    def test_atomic_concurrent_admission_and_restart(self):
        budget = ModelBudget(local_calls=3, remote_calls=1)
        def attempt(_):
            try:
                budget.reserve_call(self.store, "local")
                return True
            except QuotaExceeded:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(attempt, range(12))), 3)
        with self.assertRaises(QuotaExceeded):
            budget.reserve_call(WorkStore(self.store.root), "local")
        budget.reserve_call(self.store, "openai:model")
        with self.assertRaises(QuotaExceeded):
            budget.reserve_call(self.store, "openai:model")
        self.assertEqual(self.store.metrics()["today"]["local_calls"], 3)
        self.assertEqual(self.store.metrics()["today"]["remote_calls"], 1)

    def test_quota_blocks_model_dispatch(self):
        job = self.store.create("no model call")
        def forbidden(*_):
            self.fail("Model was called despite zero model quota")
        WorkRuntime(self.store, ScriptedModel(forbidden), budget=ModelBudget(local_calls=0)).run(self.store.claim())
        result = self.store.get(job["id"])
        self.assertEqual(result["status"], "blocked")
        self.assertIn("quota", result["output"])

    def test_remote_spend_limit_blocks_transport_and_persists_reservations(self):
        transport = Transport()
        gateway = ProviderGateway(OllamaGateway("local"), ["model"], transport, {"openai:model": (Decimal("10"), Decimal("25"))})
        job = self.store.create("public task", requested_model="openai:model", external_model_allowed=True)
        WorkRuntime(self.store, gateway, budget=ModelBudget(remote_usd=Decimal("0.00001"))).run(self.store.claim())
        self.assertEqual(self.store.get(job["id"])["status"], "blocked")
        self.assertEqual(transport.payloads, [])
        self.assertEqual(self.store.metrics()["today"]["remote_calls"], 1)
        budget = ModelBudget(remote_usd=Decimal("1"))
        budget.reserve_cost(self.store, Decimal("0.75"))
        with self.assertRaises(QuotaExceeded):
            budget.reserve_cost(WorkStore(self.store.root), Decimal("0.26"))
        self.assertEqual(Decimal(self.store.metrics()["today"]["reserved_usd"]), Decimal("0.75"))

    def test_stream_spend_gate_blocks_before_provider(self):
        transport = Transport()
        gateway = ProviderGateway(OllamaGateway("local"), ["model"], transport, {"openai:model": (Decimal("10"), Decimal("25"))})
        job = self.store.create("public chat", requested_model="openai:model", external_model_allowed=True, direct_chat=True)
        WorkRuntime(self.store, gateway, budget=ModelBudget(remote_usd=Decimal("0"))).run(self.store.claim())
        self.assertEqual(self.store.get(job["id"])["status"], "blocked")
        self.assertFalse(transport.payloads)
