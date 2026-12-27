import json
import tempfile
import unittest
from decimal import Decimal
from neuroos.cloud_model import ProviderGateway
from neuroos.work_runtime import WorkRuntime,OllamaGateway
from neuroos.work_store import WorkStore

class Transport:
    def __init__(self):self.payloads=[]
    def complete(self,payload):
        self.payloads.append(payload)
        return {"status":"completed","output":[{"type":"reasoning","summary":[{"text":"not visible"}]},{"type":"message","content":[{"type":"output_text","text":json.dumps({"kind":"answer","text":"Remote answer","evidence":[]})}]}],
                "usage":{"input_tokens":200,"output_tokens":100,"total_tokens":300}}
    def events(self,payload):
        self.payloads.append(payload)
        yield {"type":"response.reasoning_text.delta","delta":"PRIVATE"}
        yield {"type":"response.output_text.delta","delta":"Hello"}
        yield {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":2,"output_tokens":3}}}

class CloudTests(unittest.TestCase):
    def test_opt_in_routing_and_reported_usage(self):
        with tempfile.TemporaryDirectory() as d:
            store=WorkStore(d);transport=Transport()
            gateway=ProviderGateway(OllamaGateway("local"),["model"],transport,{"openai:model":(Decimal("2"),Decimal("3"))})
            for kwargs in [{"requested_model":"openai:model"},{"requested_model":"openai:model","external_model_allowed":True,"memory_enabled":True}]:
                with self.assertRaises(ValueError):store.create("test",**kwargs)
            job=store.create("public task",effort="auto",requested_model="openai:model",external_model_allowed=True)
            WorkRuntime(store,gateway).run(store.claim())
            result=store.get(job["id"]);self.assertEqual(result["output"],"Remote answer")
            self.assertFalse(transport.payloads[0]["store"]);self.assertEqual(transport.payloads[0]["model"],"model")
            self.assertEqual(store.metrics()["usage"]["input_tokens"],200)
            self.assertEqual(Decimal(store.metrics()["estimated_usd"]),Decimal("0.0007"))
            job=store.create("public chat",requested_model="openai:model",external_model_allowed=True,direct_chat=True)
            WorkRuntime(store,gateway).run(store.claim())
            result=store.get(job["id"]);self.assertEqual(result["output"],"Hello")
            self.assertNotIn("PRIVATE",json.dumps(result));self.assertTrue(transport.payloads[1]["stream"])
