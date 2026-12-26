"""check.py RESULTS.xml: the suite must fail exactly where the README says it does."""

import collections
import sys
import xml.etree.ElementTree as ElementTree

KNOWN = {
    "test_get_info_arrow_version": "pkg/arrow has no version to report",
    "test_parameter_execute": "a SELECT over several rows of parameters is not implemented",
}

tally = collections.Counter()
failed = {}
for case in ElementTree.parse(sys.argv[1]).iter("testcase"):
    bad = case.find("failure") if case.find("failure") is not None else case.find("error")
    skip = case.find("skipped")
    if bad is not None:
        failed[case.get("name").split("[")[0]] = (bad.get("message") or "")[:300]
        tally["failed"] += 1
    elif skip is not None:
        tally["failed as expected" if skip.get("type") == "pytest.xfail" else "skipped"] += 1
    else:
        tally["passed"] += 1

print(", ".join(f"{n} {what}" for what, n in sorted(tally.items())))
for name in failed:
    print(f"  {name}: {KNOWN.get(name, 'UNEXPECTED: ' + failed[name])}")
for name in KNOWN.keys() - failed.keys():
    print(f"  {name}: passes now, so take it off the list")
expected = {"passed": 277, "failed": len(KNOWN), "failed as expected": 8, "skipped": 66}
if tally != expected:
    print(f"  unexpected conformance counts (expected {expected})")
sys.exit(failed.keys() != KNOWN.keys() or tally != expected)
