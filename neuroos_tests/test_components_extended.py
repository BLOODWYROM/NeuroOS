import copy
import tempfile
import unittest
from neuroos.components import validate_components,calculate_component
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_work import ScriptedModel

CALC={"type":"calculator","title":"Invoice calculator","result_label":"Total",
      "inputs":[{"id":"price","label":"Price","min":0,"max":1000,"default":6},
                {"id":"quantity","label":"Quantity","min":0,"max":1000,"default":7}],
      "program":[{"input":"price"},{"input":"quantity"},{"op":"*"}]}
FORM={"type":"form","title":"Survey","fields":[
    {"id":"name","label":"Name","kind":"text","default":""},
    {"id":"ready","label":"Ready","kind":"check","default":False},
    {"id":"choice","label":"Choice","kind":"choice","options":["A","B"],"default":"A"}]}
TABLE={"type":"table","title":"Sales","columns":["Item","Value"],"rows":[["Banana",20],["Apple",10],["<script>not code</script>",30]]}
LINE={"type":"line","title":"Trend","items":[{"label":"Jan","value":-5},{"label":"Feb","value":6}]}

class ExtendedComponents(unittest.TestCase):
    def test_runtime_validated_components_and_arithmetic(self):
        self.assertEqual(calculate_component(CALC,{"price":6,"quantity":7}),42)
        self.assertEqual(calculate_component(CALC,{"price":8,"quantity":7}),56)
        with self.assertRaises(ValueError):calculate_component(CALC,{"price":-1,"quantity":7})
        div=copy.deepcopy(CALC);div["program"][-1]={"op":"/"}
        with self.assertRaises(ValueError):calculate_component(div,{"price":1,"quantity":0})
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkStore(tmp);job=store.create("Show an interactive example")
            WorkRuntime(store,ScriptedModel({"kind":"answer","text":"Example","evidence":[],"components":[CALC,FORM,TABLE,LINE]})).run(store.claim())
            result=store.get(job["id"])
            self.assertEqual(result["status"],"answered")
            record=next(e for e in result["events"] if e["kind"]=="components")
            self.assertEqual(record["components"],[CALC,FORM,TABLE,LINE])

    def test_rejects_arbitrary_execution_urls_and_malformed_data(self):
        for tokens in ([{"op":"exec"}],[{"input":"price"},{"input":"quantity"},{"op":"**"}],
                       [{"input":"price"}],[{"number":float("nan")}],[{"number":1},{"number":2}]):
            item={**CALC,"program":tokens}
            with self.subTest(tokens=tokens),self.assertRaises(ValueError):validate_components([item])
        for item in ({**FORM,"action":"https://evil.test"},{**FORM,"fields":[{"id":"constructor","label":"bad","kind":"text","default":""}]},
                     {**LINE,"items":[{"label":"January","value":float("inf")},{"label":"February","value":1}]},
                     {**CALC,"inputs":[{**CALC["inputs"][0],"default":1001},CALC["inputs"][1]]}):
            with self.assertRaises(ValueError):validate_components([item])

    def test_map_coordinate_schema(self):
        point={"label":"Delhi","lat":28.61,"lon":77.21}
        data={"type":"map","title":"Cities","points":[point]}
        self.assertEqual(validate_components([data]),[data])
        for change in [dict(lat=91),dict(lon=-182),dict(lat=True),dict(lon=float("inf")),dict(url="untrusted")]:
            with self.assertRaises(ValueError):
                validate_components([{**data,"points":[{**point,**change}]}])
