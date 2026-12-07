"""Idempotently configure Authentik MFA & passwordless Passkey authentication (Issue #2).

Run inside authentik-server:
  docker exec -i authentik-server ak shell < stacks/authentik/configure_mfa.py

Policy:
- Passwordless Passkey login on default-authentication-flow:
  - Identification stage enables WebAuthn Conditional UI (Passkey autofill) and links
    a dedicated passwordless flow (default-authentication-passwordless) for browsers
    without autofill support.
  - Dedicated Passkey validation stage (default-authentication-passkey-validation)
    accepts WebAuthn only, requires user verification (biometric/PIN), and denies
    unconfigured devices.
  - Existing skip policies on default-authentication-flow automatically bypass the
    Password and MFA stages when authenticated via Passkey (auth_webauthn_pwl).
- Fallback password + MFA flow (e.g. Break-glass akadmin / non-Passkey devices):
  - Allowed MFA classes: webauthn (Passkey), totp, static (recovery codes)
  - not_configured_action: configure (enforces MFA enrollment on login without lockout)
  - Enrollment choices offered: Passkey (WebAuthn, resident key & UV required) or TOTP
  - Static recovery codes: 10 tokens (12 chars each)
"""

from authentik.flows.models import (
    Flow,
    FlowAuthenticationRequirement,
    FlowDesignation,
    FlowStageBinding,
)
from authentik.stages.authenticator_static.models import AuthenticatorStaticStage
from authentik.stages.authenticator_totp.models import AuthenticatorTOTPStage
from authentik.stages.authenticator_validate.models import (
    AuthenticatorValidateStage,
    DeviceClasses,
    NotConfiguredAction,
)
from authentik.stages.authenticator_webauthn.models import (
    AuthenticatorWebAuthnStage,
    ResidentKeyRequirement,
    UserVerification,
)
from authentik.stages.identification.models import IdentificationStage
from authentik.stages.user_login.models import UserLoginStage

totp_setup = AuthenticatorTOTPStage.objects.get(name="default-authenticator-totp-setup")
webauthn_setup = AuthenticatorWebAuthnStage.objects.get(name="default-authenticator-webauthn-setup")
static_setup = AuthenticatorStaticStage.objects.get(name="default-authenticator-static-setup")
login_stage = UserLoginStage.objects.get(name="default-authentication-login")

# Require discoverable resident keys and user verification for new Passkey enrollments
webauthn_setup.resident_key_requirement = ResidentKeyRequirement.REQUIRED
webauthn_setup.user_verification = UserVerification.REQUIRED
webauthn_setup.save()

# Expand static recovery codes to 10 tokens
static_setup.token_count = 10
static_setup.token_length = 12
static_setup.save()

# Enforce MFA on default-authentication-flow (password + MFA path) with guided enrollment
validate = AuthenticatorValidateStage.objects.get(name="default-authentication-mfa-validation")
validate.device_classes = [
    DeviceClasses.WEBAUTHN,
    DeviceClasses.TOTP,
    DeviceClasses.STATIC,
]
validate.not_configured_action = NotConfiguredAction.CONFIGURE
validate.last_auth_threshold = "seconds=0"
validate.save()
validate.configuration_stages.set([webauthn_setup, totp_setup])
validate.save()

# Dedicated passwordless Passkey validation stage (UV required, WebAuthn only, deny if unconfigured)
passkey_validate, _ = AuthenticatorValidateStage.objects.update_or_create(
    name="default-authentication-passkey-validation",
    defaults={
        "device_classes": [DeviceClasses.WEBAUTHN],
        "not_configured_action": NotConfiguredAction.DENY,
        "webauthn_user_verification": UserVerification.REQUIRED,
        "last_auth_threshold": "seconds=0",
    },
)

# Dedicated passwordless flow linked from the identification stage
passwordless_flow, _ = Flow.objects.update_or_create(
    slug="default-authentication-passwordless",
    defaults={
        "name": "Welcome to authentik! (Passkey)",
        "title": "Sign in with a Passkey",
        "designation": FlowDesignation.AUTHENTICATION,
        "authentication": FlowAuthenticationRequirement.NONE,
        "compatibility_mode": False,
    },
)

FlowStageBinding.objects.update_or_create(
    target=passwordless_flow,
    stage=passkey_validate,
    defaults={
        "order": 10,
        "evaluate_on_plan": True,
        "re_evaluate_policies": False,
    },
)
FlowStageBinding.objects.update_or_create(
    target=passwordless_flow,
    stage=login_stage,
    defaults={
        "order": 20,
        "evaluate_on_plan": True,
        "re_evaluate_policies": False,
    },
)

# Wire Passkey autofill (Conditional UI) and passwordless flow into the default login screen
ident = IdentificationStage.objects.get(name="default-authentication-identification")
ident.webauthn_stage = passkey_validate
ident.passwordless_flow = passwordless_flow
ident.save()

print(
    "MFA_CONFIG_OK:",
    {
        "device_classes": validate.device_classes,
        "not_configured_action": validate.not_configured_action,
        "configuration_stages": [s.name for s in validate.configuration_stages.all()],
        "static_token_count": static_setup.token_count,
        "webauthn_setup_resident_key": webauthn_setup.resident_key_requirement,
        "webauthn_setup_user_verification": webauthn_setup.user_verification,
        "passkey_stage": passkey_validate.name,
        "passkey_user_verification": passkey_validate.webauthn_user_verification,
        "ident_webauthn_stage": ident.webauthn_stage.name,
        "ident_passwordless_flow": ident.passwordless_flow.slug,
    },
)
