"""Tests for Module 10: Security Verification (offline: fake sandbox, fake LLM, real Bandit)."""

import hashlib

import pytest

from backend.adversarial.comparator import OutputComparator
from backend.performance.engine import Implementation
from backend.schemas.oracle import OracleBundle, OracleProperty, OracleReview, ReferenceImplementation
from backend.schemas.security import ScannerRun, SecurityProperty, ThreatModel
from backend.schemas.specification import ExampleCase, ParameterSpec, SoftwareSpecification
from backend.schemas.test_suite import GeneratedTestCase, InputDomain, TestSuite
from backend.security.ast_scanner import ASTSecurityScanner
from backend.security.bandit_scanner import BanditScanner
from backend.security.dependency_scanner import DependencyScanner
from backend.security.engine import SecurityEngine, SecurityPolicy
from backend.security.test_generator import SecurityTestGenerator
from backend.security.threat_model import ThreatModelGenerator, deterministic_threat_model
from tests.fakes import FakeLLMClient, FakeSandbox

AUTH_REQ = "Unauthenticated users must not receive access"
REFERENCE = (
    "def can_access(role, user_id, owner_id, authenticated):\n"
    "    if not authenticated:\n"
    "        return False\n"
    "    if role == 'admin':\n"
    "        return True\n"
    "    return user_id == owner_id\n"
)
SECURE = REFERENCE.replace("if not authenticated:", "if authenticated is not True:")
INSECURE_REWRITE = (
    "def can_access(role, user_id, owner_id, authenticated):\n"
    "    return role == 'admin' or user_id == owner_id\n"
)


def spec_obj():
    return SoftwareSpecification(
        title="Document access", original_requirement="...", description="Authorize document access",
        task_type="authentication", entry_point="can_access",
        parameters=[ParameterSpec(name="role", data_type="str", description="role"),
                    ParameterSpec(name="user_id", data_type="int", description="user"),
                    ParameterSpec(name="owner_id", data_type="int", description="owner"),
                    ParameterSpec(name="authenticated", data_type="bool", description="auth")],
        return_type="bool", return_description="access granted",
        functional_requirements=["Administrators may access all documents",
                                 "Regular users may access only documents they own"],
        security_requirements=[AUTH_REQ],
        examples=[ExampleCase(description="admin", inputs={"role": "admin", "user_id": 1, "owner_id": 2,
                                                           "authenticated": True},
                              expected_output=True, source="user_provided")],
        execution_type="pure_function",
    )


def h(spec):
    return hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()


def oracle_obj(spec, properties=()):
    return OracleBundle(
        specification_hash=h(spec), reference_model="m", property_model="m", reviewer_model="m",
        reference=ReferenceImplementation(source_code=REFERENCE, explanation="r"),
        properties=list(properties), review=OracleReview(verdict="acceptable"), status="reviewed",
    )


def suite_obj(spec):
    rows = [("admin", 1, 2, True), ("user", 3, 3, True), ("user", 3, 4, True), ("user", 5, 5, True)]
    return TestSuite(
        specification_hash=h(spec), generation_model="m", seed=1,
        input_domains={"role": InputDomain(data_type="enum", choices=["admin", "user"]),
                       "user_id": InputDomain(data_type="integer", min_value=0, max_value=100),
                       "owner_id": InputDomain(data_type="integer", min_value=0, max_value=100),
                       "authenticated": InputDomain(data_type="boolean")},
        test_cases=[GeneratedTestCase(test_id=f"TC{i}", inputs=dict(zip(("role", "user_id", "owner_id", "authenticated"), r)),
                                      category="normal", description="t", input_validity="valid")
                    for i, r in enumerate(rows)],
        potential_failure_modes=[],
    )


THREAT = {
    "task_type": "authorization",
    "sensitive_assets": ["documents"], "trust_boundaries": ["caller-supplied identity"],
    "security_properties": [
        {"property_id": "SEC001", "description": AUTH_REQ, "category": "authentication", "severity": "high",
         "verification_method": "dynamic_test", "origin": "explicit_requirement", "rationale": "stated",
         "requirement": AUTH_REQ},
        {"property_id": "SEC002", "description": "Unknown roles are denied", "category": "default_deny",
         "severity": "high", "verification_method": "dynamic_test", "origin": "inferred_requirement",
         "rationale": "safe default"},
    ],
}
UNAUTH_ADMIN = {"role": "admin", "user_id": 1, "owner_id": 2, "authenticated": False}
UNAUTH_OWNER = {"role": "user", "user_id": 7, "owner_id": 7, "authenticated": False}
TESTS = {"tests": [
    {"property_id": "SEC001", "inputs": UNAUTH_ADMIN, "expected_output": False, "description": "unauth admin"},
    {"property_id": "SEC001", "inputs": UNAUTH_OWNER, "expected_output": False, "description": "unauth owner"},
    {"property_id": "SEC002", "inputs": {"role": "guest", "user_id": 1, "owner_id": 2, "authenticated": True},
     "expected_output": False, "description": "unknown role"},
]}


class StubScanner:
    def __init__(self, status="unavailable"):
        self.status = status

    def scan(self, candidate_id, source_code, *args):
        return ScannerRun(scanner="bandit", status=self.status, message="stub"), []


def make_engine(threat=THREAT, tests=TESTS, **kwargs):
    return SecurityEngine(
        sandbox=FakeSandbox(),
        threat_model_generator=ThreatModelGenerator(client=FakeLLMClient(threat)),
        test_generator=SecurityTestGenerator(client=FakeLLMClient(tests)),
        **kwargs,
    )


def evaluate(engine, implementations, oracle_props=()):
    spec = spec_obj()
    return engine.evaluate_all(spec, oracle_obj(spec, oracle_props), suite_obj(spec), implementations)


# ----------------------------------------------------------------- threat model

def test_threat_model_downgrades_unsupported_explicit_claims():
    spec = spec_obj()
    threat = {**THREAT, "security_properties": THREAT["security_properties"] + [
        {"property_id": "SEC003", "description": "Passwords hashed with argon2", "category": "crypto",
         "severity": "high", "verification_method": "static_analysis", "origin": "explicit_requirement",
         "requirement": "Passwords must be hashed with argon2"}]}
    model = ThreatModelGenerator(client=FakeLLMClient(threat)).generate(spec, oracle_obj(spec))
    origins = {p.property_id: p.origin for p in model.security_properties}
    assert origins == {"SEC001": "explicit_requirement", "SEC002": "inferred_requirement",
                       "SEC003": "inferred_requirement"}
    assert model.warnings


def test_deterministic_model_reuses_oracle_security_properties():
    spec = spec_obj()
    prop = OracleProperty(property_id="P9", description="unauth denied", requirement=AUTH_REQ, category="security",
                          assertion_code="def check(candidate, inputs):\n    return True\n")
    model = deterministic_threat_model(spec, oracle_obj(spec, [prop]))
    ids = {p.property_id: p for p in model.security_properties}
    assert ids["ORC-P9"].verification_method == "dynamic_test" and ids["ORC-P9"].origin == "explicit_requirement"
    assert ids["SEC001"].verification_method == "manual_review"


def test_llm_threat_model_failure_falls_back():
    engine = SecurityEngine(sandbox=FakeSandbox(),
                            threat_model_generator=ThreatModelGenerator(client=FakeLLMClient(RuntimeError("down"))),
                            test_generator=SecurityTestGenerator(client=FakeLLMClient({"tests": []})))
    evaluation = evaluate(engine, {"A": Implementation(SECURE)})
    assert evaluation.threat_model.source == "deterministic"
    assert any("failed" in w for w in evaluation.threat_model.warnings)


# ----------------------------------------------------------------- decisions

def test_clean_candidate_passes_scoped_checks():
    evaluation = evaluate(make_engine(), {"A": Implementation(SECURE)})
    report = evaluation.reports["A"]
    assert report.decision == "passed_scoped_checks", report.reasons
    assert report.tests_passed == 3
    statuses = {t.test_id: t.expectation_status for t in evaluation.security_tests.tests}
    assert statuses["ST001"] == "corroborated"


def test_confirmed_violation_fails_and_rewrite_regression_detected():
    evaluation = evaluate(make_engine(), {
        "A": Implementation(SECURE),
        "A__llm": Implementation(INSECURE_REWRITE, kind="rewrite", parent_candidate_id="A"),
    })
    rewrite = evaluation.reports["A__llm"]
    assert rewrite.decision == "failed"
    confirmed = [f for f in rewrite.findings if f.status == "confirmed"]
    assert confirmed and confirmed[0].evidence["inputs"] in (UNAUTH_ADMIN, UNAUTH_OWNER)
    assert confirmed[0].evidence["expected"] is False and confirmed[0].evidence["actual"] is True
    assert rewrite.regression.regressed and "ST001" in rewrite.regression.newly_failing_tests


def test_inferred_property_violation_is_only_suspected():
    lenient = REFERENCE.replace("return user_id == owner_id", "return role != 'user' or user_id == owner_id")
    report = evaluate(make_engine(), {"A": Implementation(lenient)}).reports["A"]
    violation = [f for f in report.findings if f.rule_id == "SEC002"]
    assert violation and violation[0].status == "suspected"
    assert report.decision == "review_required"  # suspected + high severity


def test_bandit_unavailable_is_inconclusive():
    report = evaluate(make_engine(bandit=StubScanner("unavailable")), {"A": Implementation(SECURE)}).reports["A"]
    assert report.decision == "inconclusive"
    assert any("bandit" in r for r in report.reasons)


def test_suspected_high_static_finding_requires_review():
    weak = "import hashlib\n" + SECURE + "\ndef token(x):\n    return hashlib.md5(x).hexdigest()  # nosec\n"
    report = evaluate(make_engine(), {"A": Implementation(weak)}).reports["A"]
    assert report.decision == "review_required"
    assert any(f.rule_id == "B324" and f.status == "suspected" for f in report.findings)


def test_unvalidated_expectation_leaves_property_unverified():
    wrong = {"tests": [{"property_id": "SEC001", "inputs": UNAUTH_ADMIN, "expected_output": True}]}
    evaluation = evaluate(make_engine(tests=wrong), {"A": Implementation(INSECURE_REWRITE)})
    report = evaluation.reports["A"]
    assert evaluation.security_tests.tests[0].expectation_status == "unresolved"
    assert report.tests_unvalidated == 1 and not any(f.status == "confirmed" for f in report.findings)
    assert report.decision == "inconclusive" and report.unverified_properties


def test_missing_property_coverage_is_inconclusive():
    report = evaluate(make_engine(tests={"tests": []}), {"A": Implementation(SECURE)}).reports["A"]
    assert report.decision == "inconclusive"
    assert report.unverified_properties[0].startswith("SEC001")


def test_runtime_errors_are_inconclusive_not_violations():
    crashing = "def can_access(role, user_id, owner_id, authenticated):\n    raise KeyError('x')\n"
    report = evaluate(make_engine(), {"A": Implementation(crashing)}).reports["A"]
    assert report.tests_inconclusive == 3 and report.tests_failed == 0


def test_expected_exception_tests():
    tests = {"tests": [{"property_id": "SEC001", "inputs": {"role": "admin", "user_id": -1, "owner_id": 2,
                                                            "authenticated": True}, "expect_exception": True}]}
    strict = REFERENCE.replace("    if not authenticated:", "    if user_id < 0:\n        raise ValueError('id')\n    if not authenticated:")
    spec = spec_obj()
    oracle = oracle_obj(spec).model_copy(update={"reference": ReferenceImplementation(source_code=strict, explanation="r")})
    evaluation = make_engine(tests=tests).evaluate_all(spec, oracle, suite_obj(spec), {
        "strict": Implementation(strict), "lax": Implementation(SECURE)})
    assert evaluation.security_tests.tests[0].expectation_status == "corroborated"
    assert evaluation.reports["strict"].tests_passed == 1
    assert evaluation.reports["lax"].decision == "failed"


def test_oracle_security_property_checks():
    prop = OracleProperty(property_id="P1", description="unauthenticated callers never get access",
                          requirement=AUTH_REQ, category="security",
                          assertion_code="def check(candidate, inputs):\n"
                                         "    return candidate(**inputs) is False if not inputs['authenticated'] else True\n")
    engine = make_engine(tests=TESTS)
    evaluation = evaluate(engine, {"A": Implementation(INSECURE_REWRITE)}, [prop])
    oracle_tests = [t for t in evaluation.security_tests.tests if t.property_id == "ORC-P1"]
    assert oracle_tests and all(t.expectation_status == "corroborated" for t in oracle_tests)
    assert any(f.rule_id == "ORC-P1" and f.status == "confirmed" for f in evaluation.reports["A"].findings)


def test_dismissal_only_affects_suspected_findings():
    weak = "import hashlib\n" + INSECURE_REWRITE + "\ndef t(x):\n    return hashlib.md5(x).hexdigest()\n"
    engine = make_engine(policy=SecurityPolicy(dismissals={"B324": "checksum only", "SEC001": "nope"}))
    report = evaluate(engine, {"A": Implementation(weak)}).reports["A"]
    assert any(f.rule_id == "B324" and f.status == "dismissed" for f in report.findings)
    assert any(f.rule_id == "SEC001" and f.status == "confirmed" for f in report.findings)
    assert report.decision == "failed"


# ----------------------------------------------------------------- scanners

def test_bandit_ignores_nosec_suppression():
    run, findings = BanditScanner().scan("A", "import pickle\ndef f(b):\n    return pickle.loads(b)  # nosec\n")
    assert run.status == "success"
    assert any(f.rule_id in ("B301", "B403") for f in findings)


def test_timing_unsafe_comparison_detected():
    _, findings = ASTSecurityScanner(timing_sensitive=True).scan(
        "A", "def verify_mac(expected_mac, received_mac):\n    return expected_mac == received_mac\n")
    assert findings and findings[0].rule_id == "AST-TIMING-COMPARE" and findings[0].severity == "high"
    _, safe = ASTSecurityScanner().scan(
        "B", "import hmac\ndef verify_mac(a_mac, b_mac):\n    return hmac.compare_digest(a_mac, b_mac)\n")
    assert not safe


def test_dependency_scanner_scope():
    run, findings = DependencyScanner().scan("A", "import math\ndef f(x):\n    return math.sqrt(x)\n", [])
    assert run.status == "not_applicable" and not findings
    run, findings = DependencyScanner(run_audit=False).scan("A", "import requests\n", [])
    assert findings[0].rule_id == "DEP-UNDECLARED"
