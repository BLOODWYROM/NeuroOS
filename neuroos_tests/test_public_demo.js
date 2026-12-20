const test = require("node:test");
const assert = require("node:assert/strict");
const { arithmetic, plan } = require("../public-site/demo.js");
test("calculator respects precedence and parentheses", () => {
  assert.equal(arithmetic("12 * 8 + 5"), "101");
  assert.equal(arithmetic("(12 + 8) * -5"), "-100");
  assert.equal(arithmetic("0.1 + 0.2"), "0.3");
});
test("calculator rejects malformed and executable input", () => {
  for (const value of ["1/0", "2**3", "1;alert(1)", "Math.random()", "1+)", "(2+3", "1e99", "90000000000000000*2"]) assert.throws(() => arithmetic(value));
});
test("demo state plans work without native access", () => {
  assert.equal(plan("Create a note: NeuroOS is online").result, "NeuroOS is online");
  assert.equal(plan("Calculate 12 * 8 + 5").result, "101");
  assert.equal(plan("Enable focus mode").focus, true);
  assert.equal(plan("Disable focus mode").focus, false);
  assert.throws(() => plan("Open Apple Music and play music"), /browser sandbox/);
  assert.throws(() => plan("Create a note:   "));
});
