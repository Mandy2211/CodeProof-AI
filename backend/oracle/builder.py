"""Oracle orchestration engine combining reference, properties, validation, and review."""

import hashlib

from backend.oracle.property_generator import PropertyGenerator
from backend.oracle.reference_generator import ReferenceGenerator
from backend.oracle.reviewer import OracleReviewer
from backend.oracle.validator import OracleValidator
from backend.requirements.validator import SpecificationValidator
from backend.schemas.oracle import OracleBundle, OracleReview
from backend.schemas.specification import SoftwareSpecification


class OracleBuilder:
    """Orchestrates Module 3 dynamic reference oracle synthesis from a SoftwareSpecification."""

    def __init__(
        self,
        reference_generator: ReferenceGenerator | None = None,
        property_generator: PropertyGenerator | None = None,
        validator: OracleValidator | None = None,
        reviewer: OracleReviewer | None = None,
        spec_validator: SpecificationValidator | None = None,
    ):
        self.reference_generator = reference_generator or ReferenceGenerator()
        self.property_generator = property_generator or PropertyGenerator()
        self.validator = validator or OracleValidator()
        self.reviewer = reviewer or OracleReviewer()
        self.spec_validator = spec_validator or SpecificationValidator()

    def build(self, specification: SoftwareSpecification) -> OracleBundle:
        """Build, statically validate, and independently review an OracleBundle."""
        spec_validation = self.spec_validator.validate(specification)
        if not spec_validation["valid"]:
            raise ValueError(
                "Invalid specification for oracle generation: "
                + "; ".join(spec_validation["errors"])
            )

        if specification.unresolved_requirements:
            raise ValueError(
                "Resolve ambiguous requirements before generating an oracle: "
                + "; ".join(specification.unresolved_requirements)
            )

        print("[1/4] Generating reference...", flush=True)
        reference = self.reference_generator.generate(specification)

        print("[2/4] Generating properties...", flush=True)
        properties = self.property_generator.generate(specification)

        print("[3/4] Validating oracle...", flush=True)
        errors = self.validator.validate_reference(reference, specification)
        errors.extend(self.validator.validate_properties(properties))

        if errors:
            review = OracleReview(verdict="needs_revision", issues=errors)
            status = "rejected"
        else:
            print("[4/4] Reviewing oracle...", flush=True)
            review = self.reviewer.review(specification, reference, properties)
            if review.verdict == "acceptable":
                status = "reviewed"
            elif review.verdict == "needs_revision":
                status = "rejected"
            else:
                status = "uncertain"

        spec_hash = hashlib.sha256(
            specification.model_dump_json().encode("utf-8")
        ).hexdigest()

        ref_model = (
            getattr(self.reference_generator, "last_model_used", None)
            or self.reference_generator.model
        )
        prop_model = (
            getattr(self.property_generator, "last_model_used", None)
            or self.property_generator.model
        )
        rev_model = (
            getattr(self.reviewer, "last_model_used", None)
            or self.reviewer.model
        )

        return OracleBundle(
            specification_hash=spec_hash,
            reference_model=ref_model,
            property_model=prop_model,
            reviewer_model=rev_model,
            reference=reference,
            properties=properties,
            review=review,
            validation_errors=errors,
            status=status,
        )
