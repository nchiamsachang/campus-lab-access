from dataclasses import dataclass


@dataclass(frozen=True)
class Issuer:
    name: str
    label: str
    credential_type: str
    # matches CampusLabAccess.CredentialType on chain
    type_id: int
    primary_type: str


ISSUERS = {
    "department": Issuer("department", "Department", "enrollment", 0, "EnrollmentCredential"),
    "safety_office": Issuer("safety_office", "Safety office", "safety_training", 1, "SafetyTrainingCredential"),
    "faculty_sponsor": Issuer("faculty_sponsor", "Faculty sponsor", "lab_permission", 2, "LabPermissionCredential"),
}

BY_CREDENTIAL_TYPE = {issuer.credential_type: issuer for issuer in ISSUERS.values()}
BY_PRIMARY_TYPE = {issuer.primary_type: issuer for issuer in ISSUERS.values()}
