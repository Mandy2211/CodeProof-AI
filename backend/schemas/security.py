"""Pydantic schemas for Module 10: Security Verification.

Evidence levels for findings:
  suspected     LLM threat model or a scanner flags a possible weakness
  confirmed     a deterministic test with a validated expectation shows a required
                (explicit) security property is violated
  inconclusive  the check could not be executed or its expectation is unresolved
  dismissed     contextual review established the finding is irrelevant
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

Severity = Literal["low", "medium", "high", "critical"]
FindingStatus = Literal["suspected", "confirmed", "inconclusive", "dismissed"]
SecurityDecision = Literal["passed_scoped_checks", "review_required", "inconclusive", "failed"]


class SecurityProperty(BaseModel):
    property_id: str
    description: str
    category: str
    severity: Severity
    verification_method: Literal["static_analysis", "dynamic_test", "dependency_audit", "manual_review"]
    origin: Literal["explicit_requirement", "inferred_requirement"]
    rationale: str = ""
    requirement: str = ""  # the specification text it derives from, if explicit


class ThreatModelDraft(BaseModel):
    """Shape the LLM is asked to return."""

    task_type: str
    sensitive_assets: list[str] = Field(default_factory=list)
    trust_boundaries: list[str] = Field(default_factory=list)
    security_properties: list[SecurityProperty] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unsupported_checks: list[str] = Field(default_factory=list)


class ThreatModel(ThreatModelDraft):
    """Generated once per specification; every candidate is judged against the same model."""

    specification_hash: str
    generation_model: str | None = None
    source: Literal["llm", "deterministic"] = "llm"
    warnings: list[str] = Field(default_factory=list)


class SecurityFinding(BaseModel):
    finding_id: str
    candidate_id: str
    rule_id: str
    category: str
    severity: Severity
    confidence: Literal["low", "medium", "high"] = "medium"
    status: FindingStatus = "suspected"
    description: str
    source: Literal["bandit", "semgrep", "ast", "dependency_audit", "dynamic_security_test"]
    line_number: int | None = None
    property_id: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    dismissal_reason: str | None = None


class SecurityTestCase(BaseModel):
    """A security-relevant input with an expectation derived from the contract.

    Either ``expected_output`` / ``expect_exception`` is checked, or (for oracle
    security properties) ``check_code`` defines ``check(candidate, inputs) -> bool``.
    """

    __test__ = False  # not a pytest test class

    test_id: str
    property_id: str
    inputs: dict[str, Any]
    expected_output: Any = None
    expect_exception: bool = False
    check_code: str | None = None
    expectation_status: Literal["independently_validated", "corroborated", "unresolved"]
    expectation_source: str = ""
    severity: Severity = "medium"
    description: str = ""
    input_in_domain: bool | None = None


class SecurityTestBatch(BaseModel):
    """Shape the LLM security-test generator is asked to return."""

    class Item(BaseModel):
        property_id: str
        inputs: dict[str, Any]
        expected_output: Any = None
        expect_exception: bool = False
        description: str = ""

    tests: list[Item]


class SecurityTestSuite(BaseModel):
    specification_hash: str
    tests: list[SecurityTestCase] = Field(default_factory=list)
    generation_model: str | None = None
    rejected: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ScannerRun(BaseModel):
    scanner: str
    status: Literal["success", "unavailable", "error", "not_applicable", "skipped"]
    version: str | None = None
    mandatory: bool = False
    message: str = ""


class DynamicTestOutcome(BaseModel):
    test_id: str
    property_id: str
    outcome: Literal["passed", "failed", "inconclusive", "unvalidated"]
    actual: Any = None
    detail: str = ""


class SecurityRegression(BaseModel):
    """Original versus rewrite on identical security checks."""

    original_id: str
    rewrite_id: str
    newly_failing_tests: list[str] = Field(default_factory=list)
    newly_inconclusive_tests: list[str] = Field(default_factory=list)
    fixed_tests: list[str] = Field(default_factory=list)
    new_static_signatures: list[str] = Field(default_factory=list)
    resolved_static_signatures: list[str] = Field(default_factory=list)
    regressed: bool = False
    note: str = ""


class SecurityReport(BaseModel):
    candidate_id: str
    kind: Literal["original", "rewrite"] = "original"
    parent_candidate_id: str | None = None
    source_hash: str
    decision: SecurityDecision
    reasons: list[str] = Field(default_factory=list)
    findings: list[SecurityFinding] = Field(default_factory=list)
    scanners: list[ScannerRun] = Field(default_factory=list)
    dynamic_outcomes: list[DynamicTestOutcome] = Field(default_factory=list)
    tests_passed: int = 0
    tests_failed: int = 0
    tests_inconclusive: int = 0
    tests_unvalidated: int = 0
    unverified_properties: list[str] = Field(default_factory=list)
    manual_review_properties: list[str] = Field(default_factory=list)
    regression: SecurityRegression | None = None


class SecurityEvaluation(BaseModel):
    """Saved Module 10 artifact."""

    specification_hash: str
    threat_model: ThreatModel
    security_tests: SecurityTestSuite
    reports: dict[str, SecurityReport] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
