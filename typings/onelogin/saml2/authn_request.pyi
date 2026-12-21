from .settings import OneLogin_Saml2_Settings

class OneLogin_Saml2_Authn_Request:
    def __init__(
        self,
        settings: OneLogin_Saml2_Settings,
        force_authn: bool = ...,
        is_passive: bool = ...,
        set_nameid_policy: bool = ...,
        name_id_value_req: str | None = ...,
    ) -> None: ...
    def get_request(self, deflate: bool = ...) -> str: ...
    def get_id(self) -> str: ...
