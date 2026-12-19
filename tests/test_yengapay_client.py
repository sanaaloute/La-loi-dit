import pytest

from backend.core.config import Settings
from backend.payments.yengapay import YengapayClient


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("environment", "expected_api_env"),
    [("staging", "test"), ("sandbox", "test"), ("production", "prod")],
)
async def test_yengapay_environment_controls_api_env(environment, expected_api_env, monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 201

        def json(self):
            return {"checkoutPageUrlWithPaymentToken": "https://checkout.yengapay.com/test"}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json, headers):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr("backend.payments.yengapay.httpx.AsyncClient", FakeClient)
    settings = Settings(
        _env_file=None,
        yengapay_environment=environment,
        yengapay_api_key="test-key",
        yengapay_group_id="group",
        yengapay_project_id="project",
    )
    client = YengapayClient(settings)
    result = await client.create_payment_intent(
        amount_xof=5000,
        reference="test-reference",
        articles=[{"title": "Test", "description": "Test", "price": 5000}],
    )
    assert result is not None
    assert captured["url"] == "https://api.yengapay.com/api/v1/groups/group/payment-intent/project"
    assert captured["json"]["apiEnv"] == expected_api_env
    assert captured["headers"]["x-api-key"] == "test-key"
