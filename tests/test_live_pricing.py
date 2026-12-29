import copy
import importlib
import json
import sys
import types
from decimal import Decimal

import pytest

from dss.catalog import load_catalog
from dss.pricing import load_pricing
import dss.live_pricing as live_pricing


def _set_live_rate(profile, rate):
    profile["compute"]["rate"] = rate


def test_refresh_returns_fully_validated_copy_when_adapters_succeed(monkeypatch):
    catalog = load_catalog()
    book = load_pricing()
    original = copy.deepcopy(book)

    monkeypatch.setattr(live_pricing, "_refresh_aws_profile", lambda profile: _set_live_rate(profile, "0.05"))
    monkeypatch.setattr(live_pricing, "_refresh_azure_profile", lambda profile: _set_live_rate(profile, "0.06"))
    monkeypatch.setattr(live_pricing, "_refresh_google_profile", lambda profile: _set_live_rate(profile, "0.04"))

    refreshed = live_pricing.refresh_live_pricing(catalog, book)

    assert [row["compute"]["rate"] for row in refreshed["profiles"]] == ["0.05", "0.06", "0.04"]
    assert book == original
    assert refreshed is not book


def test_refresh_marks_provider_rates_unavailable_instead_of_using_snapshot(monkeypatch):
    catalog = load_catalog()
    book = load_pricing()
    original = copy.deepcopy(book)
    monkeypatch.setattr(live_pricing, "_refresh_aws_profile", lambda profile: _set_live_rate(profile, "0.05"))

    def unsupported_azure(_profile):
        raise live_pricing.LivePricingError("Microsoft Azure", "egress", "no exact route meter mapping")

    monkeypatch.setattr(live_pricing, "_refresh_azure_profile", unsupported_azure)
    monkeypatch.setattr(live_pricing, "_refresh_google_profile", lambda _profile: None)

    refreshed = live_pricing.refresh_live_pricing(catalog, book)

    assert book == original
    azure = next(row for row in refreshed["profiles"] if row["provider"] == "Microsoft Azure")
    assert azure["compute"]["rate"] is None
    assert azure["disk"]["tiers"][0]["price"]["rate"] is None
    assert "No snapshot rate was used." in azure["compute"]["limitations"]
    assert "live rate unavailable" in azure["conditions"].lower()


def test_google_catalog_requires_one_exact_region_and_purchase_model_sku():
    base = {
        "description": "E2 Instance Core running in Belgium",
        "serviceRegions": ["europe-west1"],
        "category": {"usageType": "OnDemand"},
        "skuId": "sku-core",
    }
    found = live_pricing._google_find_sku([base], lambda description: "e2 instance core" in description, "compute")
    assert found["skuId"] == "sku-core"
    with pytest.raises(live_pricing.LivePricingError, match="expected one exact OnDemand SKU"):
        live_pricing._google_find_sku(
            [base, {**base, "skuId": "duplicate"}],
            lambda description: "e2 instance core" in description, "compute",
        )


def test_google_tier_parser_converts_usd_nanos_and_keeps_thresholds():
    sku = {
        "pricingInfo": [{
            "effectiveTime": "2026-01-01T00:00:00Z",
            "pricingExpression": {
                "usageUnit": "GiBy",
                "tieredRates": [
                    {"startUsageAmount": 0, "unitPrice": {"currencyCode": "USD", "units": "0", "nanos": 120000000}},
                    {"startUsageAmount": 1024, "unitPrice": {"currencyCode": "USD", "units": "0", "nanos": 110000000}},
                ],
            },
        }],
    }
    assert live_pricing._google_tier_rates(sku, {"giby"}, "egress") == [
        (Decimal(0), Decimal("0.12")), (Decimal(1024), Decimal("0.11")),
    ]


def test_azure_refresh_rejects_ambiguous_egress_route(monkeypatch):
    profile = next(row for row in load_pricing()["profiles"] if row["provider"] == "Microsoft Azure")
    meter_ids = live_pricing._AZURE_METER_IDS

    def item(meter_id, unit, **fields):
        return {
            "meterId": meter_id,
            "currencyCode": "USD",
            "type": "Consumption",
            "armRegionName": "westeurope",
            "unitOfMeasure": unit,
            "effectiveStartDate": "2026-01-01T00:00:00Z",
            "effectiveEndDate": "2027-01-01T00:00:00Z",
            "retailPrice": 1.0,
            **fields,
        }

    def azure_items(_filters, component):
        if component == "compute":
            return [item(meter_ids["compute"], "1 Hour", armSkuName="Standard_B2s")]
        if component == "disk":
            return [
                item(meter_id, "1/Month", skuName=sku_name)
                for sku_name, meter_id in meter_ids["disk"].items()
            ]
        return [item(meter_ids["operations"], "10,000", skuName="E4 LRS")]

    monkeypatch.setattr(live_pricing, "_azure_items", azure_items)

    with pytest.raises(live_pricing.LivePricingError, match="Microsoft Azure live pricing failed for egress"):
        live_pricing._refresh_azure_profile(profile)


def test_azure_mgn_egress_maps_live_tiers_after_the_separate_allowance():
    profile = next(row for row in load_pricing()["profiles"] if row["provider"] == "Microsoft Azure")
    boundaries_and_rates = [
        ("0", "0"),
        ("100", "0.087"),
        ("10335", "0.083"),
        ("51295", "0.07"),
        ("153695", "0.05"),
        ("512095", "0.05"),
    ]
    items = [
        {
            "meterId": "9995d93a-7d35-4d3f-9c69-7a7fea447ef4",
            "armRegionName": "westeurope",
            "currencyCode": "USD",
            "type": "Consumption",
            "serviceName": "Bandwidth",
            "productName": "Rtn Preference: MGN",
            "meterName": "Standard Data Transfer Out",
            "skuName": "Standard",
            "unitOfMeasure": "1 GB",
            "effectiveStartDate": "2022-05-01T00:00:00Z",
            "tierMinimumUnits": boundary,
            "retailPrice": rate,
        }
        for boundary, rate in boundaries_and_rates
    ]

    tiers = live_pricing._azure_egress_tiers(items, "westeurope", profile)

    assert [row["up_to"] for row in tiers] == ["10235", "51195", "153595", "499900"]
    assert [row["price"]["rate"] for row in tiers] == ["0.087", "0.083", "0.07", "0.05"]


def test_aws_get_products_uses_exact_filters_and_checks_product_sku():
    attrs = {
        "instanceType": "t3.medium",
        "location": "EU (Ireland)",
        "operatingSystem": "Linux",
    }
    product = {
        "product": {"sku": "sku-123", "attributes": attrs},
        "terms": {
            "OnDemand": {
                "term-1": {
                    "priceDimensions": {
                        "dimension-1": {
                            "unit": "Hrs",
                            "beginRange": "0",
                            "endRange": "Inf",
                            "pricePerUnit": {"USD": "0.05"},
                        }
                    }
                }
            }
        },
    }

    class Client:
        def __init__(self):
            self.requests = []

        def get_products(self, **request):
            self.requests.append(request)
            return {"PriceList": [json.dumps(product)]}

    client = Client()
    result = live_pricing._aws_find_product(client, "AmazonEC2", attrs, "sku-123", "compute")

    assert result == product
    assert client.requests[0]["ServiceCode"] == "AmazonEC2"
    assert client.requests[0]["MaxResults"] == 100
    assert {item["Field"]: item["Value"] for item in client.requests[0]["Filters"]} == attrs
    dimensions = live_pricing._aws_dimensions(result, "Hrs", "compute")
    assert live_pricing._aws_usd(dimensions[0], "compute") == Decimal("0.05")


def test_aws_product_failure_is_provider_specific_and_bounded():
    class Client:
        def __init__(self):
            self.calls = 0

        def get_products(self, **_request):
            self.calls += 1
            return {"PriceList": [], "NextToken": f"token-{self.calls}"}

    client = Client()
    with pytest.raises(live_pricing.LivePricingError, match="Amazon Web Services live pricing failed"):
        live_pricing._aws_find_product(client, "AmazonEC2", {}, "missing", "compute")
    assert client.calls == live_pricing._AWS_PAGE_LIMIT


def test_import_does_not_instantiate_provider_clients(monkeypatch):
    calls = []
    boto3 = types.ModuleType("boto3")
    boto3.client = lambda *args, **kwargs: calls.append((args, kwargs))
    monkeypatch.setitem(sys.modules, "boto3", boto3)

    importlib.reload(live_pricing)

    assert calls == []
