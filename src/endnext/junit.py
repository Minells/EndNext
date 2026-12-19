"""Render one JUnit test case per saved assertion."""

import re
from io import BytesIO
from xml.etree import ElementTree as xml

from .baseline import CheckKey
from .reporting import SavedReport

_INVALID_XML = re.compile(
    r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]"
)
_OUTCOME = {
    "FAIL": "failure",
    "ERROR": "error",
    "INCONCLUSIVE": "skipped",
    "SKIPPED": "skipped",
}


def render_junit(report: SavedReport) -> str:
    suite = xml.Element(
        "testsuite",
        name="EndNext",
        tests=str(sum(report.counts.values())),
        failures=str(report.counts["FAIL"]),
        errors=str(report.counts["ERROR"]),
        skipped=str(report.counts["SKIPPED"] + report.counts["INCONCLUSIVE"]),
    )
    for case in report.cases:
        for assertion in case.assertions:
            key = CheckKey.for_case(case, assertion.rule)
            fingerprint = key.fingerprint(assertion.field, assertion.constraint)
            testcase = xml.SubElement(
                suite,
                "testcase",
                classname=_INVALID_XML.sub("", f"{key.method} {key.path_template}"),
                name=_INVALID_XML.sub("", f"{key.case} {key.rule} [{fingerprint}]"),
            )
            tag = _OUTCOME.get(assertion.verdict)
            reason = _INVALID_XML.sub("", assertion.reason)
            if tag:
                element = xml.SubElement(
                    testcase, tag, message=reason, type=assertion.verdict
                )
                element.text = reason
            detail = [
                f"endnext.verdict={assertion.verdict}",
                f"endnext.fingerprint={fingerprint}",
            ]
            if assertion.field is not None:
                detail.append("endnext.field=" + _INVALID_XML.sub("", assertion.field))
            if assertion.truncated:
                detail.append("endnext.findings_truncated=true")
            if assertion.verdict == "WARN":
                detail.append(reason)
            xml.SubElement(testcase, "system-out").text = "\n".join(detail)
    xml.indent(suite)
    output = BytesIO()
    xml.ElementTree(suite).write(output, encoding="utf-8", xml_declaration=True)
    return output.getvalue().decode("utf-8")
