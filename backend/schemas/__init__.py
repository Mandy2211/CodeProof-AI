"""Pydantic schemas for dynamic specifications, implementations, oracles, and test suites."""

from backend.schemas.execution import (
    ExecutionConfig,
    ExecutionReport,
    ExecutionRequest,
    ExecutionResult,
    PropertyResult,
    TestExecutionRecord,
)
from backend.schemas.implementation import (
    CandidateImplementation,
    ImplementationBatch,
)
from backend.schemas.oracle import (
    OracleBundle,
    OracleProperty,
    OracleReview,
    PropertyCollection,
    ReferenceImplementation,
)
from backend.schemas.specification import (
    BehaviouralProperty,
    ExampleCase,
    ParameterSpec,
    SoftwareSpecification,
)
from backend.schemas.test_suite import (
    GeneratedTestCase,
    InputDomain,
    TestPlan,
    TestSuite,
)

__all__ = [
    "BehaviouralProperty",
    "CandidateImplementation",
    "ExampleCase",
    "ExecutionConfig",
    "ExecutionReport",
    "ExecutionRequest",
    "ExecutionResult",
    "GeneratedTestCase",
    "ImplementationBatch",
    "InputDomain",
    "OracleBundle",
    "OracleProperty",
    "OracleReview",
    "ParameterSpec",
    "PropertyCollection",
    "PropertyResult",
    "ReferenceImplementation",
    "SoftwareSpecification",
    "TestExecutionRecord",
    "TestPlan",
    "TestSuite",
]
