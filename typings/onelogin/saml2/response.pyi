from .settings import OneLogin_Saml2_Settings

class OneLogin_Saml2_Response:
    def __init__(self, settings: OneLogin_Saml2_Settings, response: str) -> None: ...
    def is_valid(
        self,
        request_data: dict[str, object],
        request_id: str | None = ...,
        raise_exceptions: bool = ...,
    ) -> bool: ...
