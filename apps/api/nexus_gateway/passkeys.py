"""WebAuthn ceremonies for the single Nexus owner. Cryptographic checks are delegated to py_webauthn."""

import json
import secrets
from typing import Any

from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.cose import COSEAlgorithmIdentifier
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from nexus_gateway.config import GatewayConfig
from nexus_gateway.store import AuthStore, StoreError, digest

RP_NAME = "Nexus Intelligence"
ALGORITHMS = [
    COSEAlgorithmIdentifier.ECDSA_SHA_256,
    COSEAlgorithmIdentifier.EDDSA,
    COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256,
]


class AuthenticationFailed(Exception):
    """Generic failure. The reason is for local logs only."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _options(options: object) -> dict[str, Any]:
    return dict(json.loads(options_to_json(options)))  # type: ignore[arg-type]


def _credential_id(credential: object) -> bytes:
    if not isinstance(credential, dict):
        raise AuthenticationFailed("malformed_credential")
    raw = credential.get("rawId")
    if not isinstance(raw, str) or not raw or len(raw) > 1400:
        raise AuthenticationFailed("malformed_credential")
    try:
        return base64url_to_bytes(raw)
    except (ValueError, TypeError):
        raise AuthenticationFailed("malformed_credential") from None


def registration_options(store: AuthStore, config: GatewayConfig, invite: str) -> dict[str, Any]:
    invite_hash = digest(invite)
    if not store.invite_open(invite_hash):
        raise AuthenticationFailed("invite_unavailable")
    challenge = secrets.token_bytes(32)
    options = generate_registration_options(
        rp_id=config.rp_id,
        rp_name=RP_NAME,
        user_name="owner",
        user_id=store.owner_handle(),
        user_display_name="Nexus owner",
        challenge=challenge,
        timeout=config.ceremony_seconds * 1000,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            require_resident_key=True,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=c.credential_id)
            for c in store.credentials(include_revoked=False)
            if c.rp_id == config.rp_id
        ],
        supported_pub_key_algs=ALGORITHMS,
    )
    try:
        ceremony = store.start_ceremony("register", challenge, config.ceremony_seconds, invite_hash)
    except StoreError as error:
        raise AuthenticationFailed(str(error)) from None
    return {"ceremony": ceremony, "options": _options(options)}


def register(store: AuthStore, config: GatewayConfig, ceremony: str, credential: object) -> str:
    try:
        state = store.consume_ceremony(ceremony, "register")
    except StoreError as error:
        raise AuthenticationFailed(str(error)) from None
    if state.invite_hash is None:
        raise AuthenticationFailed("invite_unavailable")
    _credential_id(credential)
    try:
        verified = verify_registration_response(
            credential=credential,  # type: ignore[arg-type]
            expected_challenge=state.challenge,
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
            require_user_presence=True,
            require_user_verification=True,
            supported_pub_key_algs=ALGORITHMS,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError):
        raise AuthenticationFailed("registration_rejected") from None
    if not verified.user_verified:
        raise AuthenticationFailed("user_not_verified")
    try:
        return store.add_credential(
            invite_hash=state.invite_hash,
            credential_id=verified.credential_id,
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
            rp_id=config.rp_id,
            device_type=str(verified.credential_device_type.value),
            backed_up=verified.credential_backed_up,
        )
    except StoreError as error:
        raise AuthenticationFailed(str(error)) from None


def authentication_options(store: AuthStore, config: GatewayConfig) -> dict[str, Any]:
    challenge = secrets.token_bytes(32)
    # Discoverable credentials keep registered credential identifiers out of public responses.
    options = generate_authentication_options(
        rp_id=config.rp_id,
        challenge=challenge,
        timeout=config.ceremony_seconds * 1000,
        allow_credentials=[],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    try:
        ceremony = store.start_ceremony("login", challenge, config.ceremony_seconds)
    except StoreError as error:
        raise AuthenticationFailed(str(error)) from None
    return {"ceremony": ceremony, "options": _options(options)}


def authenticate(store: AuthStore, config: GatewayConfig, ceremony: str, credential: object) -> bytes:
    """Verify an assertion and return the credential identifier that may open a session."""
    try:
        state = store.consume_ceremony(ceremony, "login")
    except StoreError as error:
        raise AuthenticationFailed(str(error)) from None
    credential_id = _credential_id(credential)
    record = store.active_credential(credential_id, config.rp_id)
    if record is None:
        raise AuthenticationFailed("unknown_or_revoked_credential")
    assert isinstance(credential, dict)
    response = credential.get("response")
    handle = response.get("userHandle") if isinstance(response, dict) else None
    if handle is not None:
        try:
            if not isinstance(handle, str) or base64url_to_bytes(handle) != store.owner_handle():
                raise AuthenticationFailed("user_handle_mismatch")
        except (ValueError, TypeError):
            raise AuthenticationFailed("user_handle_mismatch") from None
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=state.challenge,
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
            credential_public_key=record.public_key,
            credential_current_sign_count=record.sign_count,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError):
        raise AuthenticationFailed("assertion_rejected") from None
    if not verified.user_verified:
        raise AuthenticationFailed("user_not_verified")
    try:
        store.record_use(credential_id, verified.new_sign_count, verified.credential_backed_up)
    except StoreError as error:
        raise AuthenticationFailed(str(error)) from None
    return credential_id
