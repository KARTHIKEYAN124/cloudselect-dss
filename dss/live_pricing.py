"""Strict, bounded live pricing adapters for the catalogued VM pricing book.

The public entry point is :func:`refresh_live_pricing`. Provider clients and
credential discovery are deliberately lazy so importing this module is offline.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from dss.catalog import load_catalog
from dss.pricing import IDENTITY_FIELDS, load_pricing

__all__ = ["LivePricingError", "refresh_live_pricing"]

_AWS_API_DOC = "https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-ppslong.html"
_AZURE_API = "https://prices.azure.com/api/retail/prices"
_AZURE_API_VERSION = "2023-01-01-preview"
_GOOGLE_API = "https://cloudbilling.googleapis.com/v1/services/6F81-5844-456A/skus"
_GOOGLE_API_DOC = "https://docs.cloud.google.com/billing/docs/reference/rest/v1/services.skus/list"
_AZURE_METER_IDS = {
    "compute": "15a6938e-e86b-4b1b-9a76-7cce5581553a",
    "disk": {
        "E1 LRS": "6bc45320-53f2-48bb-9dab-6ba403926957",
        "E2 LRS": "24c319d7-334b-4b9b-9c0a-5ea18ef2eefd",
        "E3 LRS": "3691605f-159d-48e5-a8b3-5f2a44d3dd0c",
        "E4 LRS": "775e5810-2052-4002-9e12-c157326e79ea",
        "E6 LRS": "c743552a-d863-435e-8c2c-f7ec6a8d00cf",
        "E10 LRS": "97258e5f-0fa0-47c0-accd-96b7aee6361f",
    },
    "operations": "ce957933-8287-4f8b-83ee-53a5cbe056d9",
}
_AWS_SKUS = {
    "compute": "47NTBKB4KMUU98P8",
    "disk": "TXACT7E3PV6ZX2NM",
    "egress": "FSEU4E6BRE95JTX8",
}
_EXPECTED_PROFILES = {
    ("aws_t3_medium", "Amazon Web Services", "t3.medium", "eu-west-1"),
    ("azure_b2s", "Microsoft Azure", "Standard_B2s", "westeurope"),
    ("gcp_e2_medium", "Google Cloud", "e2-medium", "europe-west1"),
}
_AWS_PAGE_LIMIT = 3
_AZURE_PAGE_LIMIT = 5
_GOOGLE_PAGE_LIMIT = 5
_HTTP_TIMEOUT = 15


class LivePricingError(RuntimeError):
    """A provider-specific live pricing failure with an actionable reason."""

    def __init__(self, provider: str, component: str | None = None, reason: str | None = None):
        if component is None and reason is None:
            message = str(provider)
            known_provider = next(
                (name for name in ("Amazon Web Services", "Microsoft Azure", "Google Cloud") if name in message),
                "Live pricing provider",
            )
            if known_provider == "Live pricing provider" and "aws" in message.lower():
                known_provider = "Amazon Web Services"
            self.provider = known_provider
            self.component = "unspecified"
            self.reason = message
            super().__init__(message)
            return
        if component is None or reason is None:
            raise TypeError("LivePricingError requires provider, component, and reason.")
        self.provider = provider
        self.component = component
        self.reason = reason
        super().__init__(f"{provider} live pricing failed for {component}: {reason}")


def refresh_live_pricing(catalog: dict, book: dict) -> dict:
    """Return a fully refreshed, validated pricing book for the catalog's VMs.

    This operation is transactional: it validates copies of its inputs, never
    mutates them, and raises instead of returning a partially refreshed book.
    """
    try:
        checked_catalog = load_catalog(content=json.dumps(catalog).encode("utf-8"))
        checked_book = load_pricing(content=json.dumps(book).encode("utf-8"))
    except (TypeError, ValueError, UnicodeError) as error:
        raise LivePricingError(
            "Pricing configuration", "validation",
            f"the supplied catalog or pricing book is invalid ({error})",
        ) from error

    if checked_book["capacity_catalog_version"] != checked_catalog["catalog_version"]:
        raise LivePricingError(
            "Pricing configuration", "catalog",
            "the pricing book targets a different catalog version; load a matching snapshot first.",
        )
    if (checked_book["operating_system"] != "Linux x86-64, no separately licensed OS image"
            or checked_book["purchase_model"] != "On-demand pay-as-you-go, shared tenancy, one VM"):
        raise LivePricingError(
            "Pricing configuration", "scope",
            "only the catalogued Linux, on-demand, shared-tenancy comparison is supported.",
        )

    catalog_rows = {row["id"]: row for row in checked_catalog["alternatives"]}
    profiles = {row["id"]: row for row in checked_book["profiles"]}
    catalog_keys = {
        (row["id"], row["provider"], row["sku"], row["region"])
        for row in checked_catalog["alternatives"]
    }
    profile_keys = {
        tuple(row[key] for key in IDENTITY_FIELDS)
        for row in checked_book["profiles"]
    }
    if catalog_keys != _EXPECTED_PROFILES or profile_keys != _EXPECTED_PROFILES:
        raise LivePricingError(
            "Pricing configuration", "inventory",
            "the live adapter supports only aws_t3_medium, azure_b2s, and gcp_e2_medium with their catalogued SKU and region values.",
        )
    for profile_id, profile in profiles.items():
        catalog_row = catalog_rows[profile_id]
        if any(profile[key] != catalog_row[key] for key in IDENTITY_FIELDS):
            raise LivePricingError(
                profile["provider"], "identity",
                f"profile {profile_id} does not match its catalogued SKU and region.",
            )

    refreshed = copy.deepcopy(checked_book)
    for profile in refreshed["profiles"]:
        try:
            if profile["provider"] == "Amazon Web Services":
                _refresh_aws_profile(profile)
            elif profile["provider"] == "Microsoft Azure":
                _refresh_azure_profile(profile)
            elif profile["provider"] == "Google Cloud":
                _refresh_google_profile(profile)
            else:
                raise LivePricingError(profile["provider"], "inventory", "provider is not supported.")
        except LivePricingError as error:
            _mark_profile_unavailable(profile, error)

    refreshed["pricing_version"] = f"{date.today().isoformat()}.1"

    try:
        return load_pricing(content=json.dumps(refreshed).encode("utf-8"))
    except (TypeError, ValueError, UnicodeError) as error:
        raise LivePricingError(
            "Pricing configuration", "validation",
            f"provider data did not produce a valid pricing book ({error})",
        ) from error


def _refresh_aws_profile(profile: dict) -> None:
    provider = profile["provider"]
    try:
        import boto3
    except ImportError as error:
        raise LivePricingError(
            provider, "credentials",
            "install boto3 and configure the standard AWS credential chain with pricing:GetProducts read access.",
        ) from error

    try:
        client = boto3.client("pricing", region_name="us-east-1")
    except Exception as error:
        raise _aws_error("credentials", error) from error

    compute = _aws_find_product(client, "AmazonEC2", {
        "productFamily": "Compute Instance",
        "instanceType": "t3.medium",
        "location": "EU (Ireland)",
        "operatingSystem": "Linux",
        "tenancy": "Shared",
        "preInstalledSw": "NA",
        "capacitystatus": "Used",
        "licenseModel": "No License Required",
        "operation": "RunInstances",
    }, _AWS_SKUS["compute"], "compute")
    _set_rate(profile["compute"], compute, "Hrs", "compute")

    disk = _aws_find_product(client, "AmazonEC2", {
        "productFamily": "Storage",
        "location": "EU (Ireland)",
        "volumeApiName": "gp3",
        "volumeType": "General Purpose",
        "usagetype": "EUC1-EBS:VolumeUsage.gp3",
    }, _AWS_SKUS["disk"], "disk")
    _set_rate(profile["disk"]["capacity_rate"], disk, "GB-Mo", "disk")

    egress = _aws_find_product(client, "AWSDataTransfer", {
        "productFamily": "Data Transfer",
        "fromLocation": "EU (Ireland)",
        "toLocation": "External",
        "transferType": "AWS Outbound",
        "usagetype": "EU-DataTransfer-Out-Bytes",
    }, _AWS_SKUS["egress"], "egress")
    dimensions = _aws_dimensions(egress, "GB", "egress")
    expected_ends = (Decimal("10240"), Decimal("51200"), Decimal("153600"), None)
    if len(dimensions) != len(expected_ends) or len(profile["egress"]["tiers"]) != len(expected_ends):
        raise _aws_error("egress", None, "the filtered product did not return the four expected public tiers.")
    expected_begins = (Decimal("0"), Decimal("10240"), Decimal("51200"), Decimal("153600"))
    for index, (dimension, expected_end, tier) in enumerate(
        zip(dimensions, expected_ends, profile["egress"]["tiers"])
    ):
        try:
            actual_begin = _decimal(dimension.get("beginRange"), "AWS egress tier")
            model_end = _decimal(tier["up_to"], "pricing egress tier")
            actual_end = (
                None if expected_end is None and dimension.get("endRange") == "Inf"
                else _decimal(dimension.get("endRange"), "AWS egress tier")
            )
        except ValueError as error:
            raise _aws_error("egress", error) from error
        expected_model_end = Decimal("511900") if index == len(expected_ends) - 1 else expected_end
        if (actual_begin != expected_begins[index] or actual_end != expected_end
                or model_end != expected_model_end):
            raise _aws_error("egress", None, "the filtered product tier boundaries differ from the pricing model.")
        tier["price"]["rate"] = _decimal_string(_aws_usd(dimension, "egress"))
        tier["price"]["source"] = _source(
            _AWS_API_DOC, f"SKU {_AWS_SKUS['egress']}, EU (Ireland) to External, "
            f"AWS Outbound, On-Demand tier {index + 1}; live GetProducts result."
        )


def _aws_find_product(client, service_code: str, attributes: dict, expected_sku: str, component: str) -> dict:
    filters = [
        {"Type": "TERM_MATCH", "Field": field, "Value": value}
        for field, value in attributes.items()
    ]
    token = None
    products = []
    try:
        for _ in range(_AWS_PAGE_LIMIT):
            request = {
                "ServiceCode": service_code,
                "Filters": filters,
                "FormatVersion": "aws_v1",
                "MaxResults": 100,
            }
            if token:
                request["NextToken"] = token
            response = client.get_products(**request)
            products.extend(json.loads(item) for item in response.get("PriceList", []))
            token = response.get("NextToken")
            if not token:
                break
        if token:
            raise _aws_error(
                component, None,
                "the exact filters returned more than 300 products; narrow the filters before refreshing.",
            )
    except LivePricingError:
        raise
    except Exception as error:
        raise _aws_error(component, error) from error

    matching = [
        item for item in products
        if item.get("product", {}).get("sku") == expected_sku
        and all(item.get("product", {}).get("attributes", {}).get(key) == value
                for key, value in attributes.items())
    ]
    if len(matching) != 1:
        raise _aws_error(
            component, None,
            f"expected exactly one filtered product with SKU {expected_sku}, found {len(matching)}; verify region, SKU, and product mapping.",
        )
    return matching[0]


def _aws_dimensions(product: dict, expected_unit: str, component: str) -> list[dict]:
    try:
        terms = product["terms"]["OnDemand"]
        dimensions = [
            dimension
            for term in terms.values()
            for dimension in term["priceDimensions"].values()
            if dimension.get("unit") == expected_unit
            and dimension.get("pricePerUnit", {}).get("USD") is not None
        ]
    except (KeyError, TypeError, AttributeError) as error:
        raise _aws_error(component, error) from error
    if not dimensions:
        raise _aws_error(component, None, f"no On-Demand USD price dimension with unit {expected_unit} was returned.")
    try:
        dimensions.sort(key=lambda item: _decimal(item.get("beginRange"), component))
    except (InvalidOperation, ValueError) as error:
        raise _aws_error(component, error) from error
    return dimensions


def _aws_usd(dimension: dict, component: str) -> Decimal:
    try:
        return _decimal(dimension.get("pricePerUnit", {}).get("USD"), component)
    except ValueError as error:
        raise _aws_error(component, error) from error


def _set_rate(target: dict, product: dict, api_unit: str, component: str) -> None:
    dimensions = _aws_dimensions(product, api_unit, component)
    if len(dimensions) != 1 or dimensions[0].get("beginRange") != "0" or dimensions[0].get("endRange") != "Inf":
        raise _aws_error(component, None, "the exact product did not return one un-tiered On-Demand price.")
    target["rate"] = _decimal_string(_aws_usd(dimensions[0], component))
    target["source"] = _source(
        _AWS_API_DOC,
        f"SKU {product['product']['sku']}, EU (Ireland), Linux/shared On-Demand where applicable; "
        f"GetProducts price dimension {api_unit}."
    )


def _aws_error(component: str, error: Exception | None, reason: str | None = None) -> LivePricingError:
    if reason is None:
        if error is None:
            reason = "the pricing response did not match the exact product mapping."
        elif error.__class__.__name__ in {"NoCredentialsError", "PartialCredentialsError", "UnauthorizedException"}:
            reason = "configure the standard AWS credential chain with read-only pricing:GetProducts access."
        elif error.__class__.__name__ in {"ValueError", "InvalidOperation", "KeyError", "TypeError"}:
            reason = "GetProducts returned an unexpected price or tier shape; verify the exact SKU mapping and current API dimensions."
        else:
            reason = f"GetProducts request failed ({error.__class__.__name__}); verify AWS connectivity and read-only pricing:GetProducts access."
    return LivePricingError("Amazon Web Services", component, reason)


def _refresh_azure_profile(profile: dict) -> None:
    provider = profile["provider"]
    region = profile["region"]
    compute_filter = (
        f"armRegionName eq '{region}' and priceType eq 'Consumption' "
        f"and serviceName eq 'Virtual Machines' and armSkuName eq '{profile['sku']}'"
    )
    compute_items = _azure_items(compute_filter, "compute")
    compute_item = _azure_current_item(compute_items, _AZURE_METER_IDS["compute"], "compute")
    compute_rate = _azure_live_rate(
        compute_item, _AZURE_METER_IDS["compute"], region, profile["sku"], "1 Hour", "compute",
        sku_field="armSkuName",
    )
    profile["compute"]["rate"] = _decimal_string(compute_rate)
    profile["compute"]["source"] = _source(
        _azure_query_url(compute_filter),
        f"West Europe {profile['sku']} Linux/non-Windows Consumption meter "
        f"{_AZURE_METER_IDS['compute']}; effective {compute_item.get('effectiveStartDate')}."
    )

    sku_names = tuple(_AZURE_METER_IDS["disk"])
    disk_filter = (
        f"armRegionName eq '{region}' and priceType eq 'Consumption' and serviceName eq 'Storage' "
        "and productName eq 'Standard SSD Managed Disks' and ("
        + " or ".join(f"skuName eq '{name}'" for name in sku_names)
        + ")"
    )
    disk_items = _azure_items(disk_filter, "disk")
    for tier in profile["disk"]["tiers"]:
        sku_name = f"E{_tier_capacity(tier['max_gib'])} LRS"
        meter_id = _AZURE_METER_IDS["disk"].get(sku_name)
        if meter_id is None:
            raise LivePricingError(provider, "disk", f"no reviewed meter mapping exists for {sku_name}.")
        item = _azure_current_item(disk_items, meter_id, "disk")
        rate = _azure_live_rate(
            item, meter_id, region, sku_name, "1/Month", "disk", sku_field="skuName",
        )
        tier["price"]["rate"] = _decimal_string(rate)
        tier["price"]["source"] = _source(
            _azure_query_url(disk_filter),
            f"West Europe Standard SSD {sku_name} Disk meter {meter_id}; "
            f"effective {item.get('effectiveStartDate')}."
        )

    operations_filter = (
        f"armRegionName eq '{region}' and priceType eq 'Consumption' and serviceName eq 'Storage' "
        "and productName eq 'Standard SSD Managed Disks' and skuName eq 'E4 LRS'"
    )
    operations_items = _azure_items(operations_filter, "additional")
    operations_item = _azure_current_item(operations_items, _AZURE_METER_IDS["operations"], "additional")
    operations_rate = _azure_live_rate(
        operations_item, _AZURE_METER_IDS["operations"], region, "E4 LRS", "10,000", "additional",
        sku_field="skuName",
    )
    operation = next(
        (item for item in profile["additional"] if item["name"] == "Standard SSD boot and data operations"),
        None,
    )
    if operation is None:
        raise LivePricingError(provider, "additional", "the expected Standard SSD operations line item is missing.")
    operation["price"]["rate"] = _decimal_string(operations_rate)
    operation["price"]["source"] = _source(
        _azure_query_url(operations_filter),
        f"West Europe E4 LRS Disk Operations meter {_AZURE_METER_IDS['operations']}; "
        f"effective {operations_item.get('effectiveStartDate')}."
    )

    egress_filter = (
        f"armRegionName eq '{region}' and priceType eq 'Consumption' and serviceName eq 'Bandwidth' "
        "and productName eq 'Rtn Preference: MGN' and meterName eq 'Standard Data Transfer Out'"
    )
    egress_items = _azure_items(egress_filter, "egress")
    tiers = _azure_egress_tiers(egress_items, region, profile)
    profile["egress"]["tiers"] = tiers
    profile["egress"]["limitations"] = (
        "The rate schedule is the West Europe Metered routing preference (MGN), priced by total account traffic. "
        "The comparison separately assumes the published 100 GB allowance is fully available. "
        "Traffic beyond the modelled 500 TB cap requires a quote."
    )


def _azure_egress_tiers(items: list[dict], region: str, profile: dict) -> list[dict]:
    provider = "Microsoft Azure"
    expected_meter = "9995d93a-7d35-4d3f-9c69-7a7fea447ef4"
    required = {
        "armRegionName": region,
        "currencyCode": "USD",
        "type": "Consumption",
        "serviceName": "Bandwidth",
        "productName": "Rtn Preference: MGN",
        "meterName": "Standard Data Transfer Out",
        "skuName": "Standard",
        "unitOfMeasure": "1 GB",
    }
    current_date = date.today()
    matching = []
    for item in items:
        if (str(item.get("meterId", "")).lower() != expected_meter
                or any(item.get(key) != value for key, value in required.items())):
            continue
        start = item.get("effectiveStartDate")
        try:
            if not start or date.fromisoformat(start[:10]) > current_date:
                continue
            end = item.get("effectiveEndDate")
            if end and date.fromisoformat(end[:10]) < current_date:
                continue
            boundary = _decimal(item.get("tierMinimumUnits"), "Azure egress tier")
            rate = _decimal(item.get("retailPrice"), "Azure egress rate")
        except (ValueError, TypeError) as error:
            raise LivePricingError(provider, "egress", "the meter returned an invalid effective date or tier.") from error
        matching.append((boundary, start, rate, item))

    matching.sort(key=lambda row: row[0])
    if len(matching) < 3 or len({row[0] for row in matching}) != len(matching):
        raise LivePricingError(provider, "egress", "the route-specific MGN meter did not return a unique tier schedule.")
    allowance = _decimal(profile["egress"]["allowance"], "Azure egress allowance")
    if matching[0][0] != 0 or matching[0][2] != 0 or matching[1][0] != allowance:
        raise LivePricingError(
            provider, "egress",
            "the MGN tier schedule no longer matches the separately modelled 100 GB allowance.",
        )

    existing_tiers = profile["egress"]["tiers"]
    if not existing_tiers:
        raise LivePricingError(provider, "egress", "the pricing book has no reviewed tier cap.")
    cap = _decimal(existing_tiers[-1]["up_to"], "Azure egress model cap")
    paid = matching[1:]
    output = []
    for index, (boundary, _, rate, item) in enumerate(paid):
        next_boundary = paid[index + 1][0] - allowance if index + 1 < len(paid) else cap
        upper = min(next_boundary, cap)
        if upper <= 0:
            raise LivePricingError(provider, "egress", "the MGN tier boundaries do not cover the modelled traffic.")
        if output and output[-1]["price"]["rate"] == _decimal_string(rate):
            output[-1]["up_to"] = _decimal_string(upper)
            output[-1]["price"]["source"]["scope"] += (
                f"; adjacent identical MGN tier beginning at {boundary} GB."
            )
            continue
        source = _source(
            _azure_query_url(
                f"armRegionName eq '{region}' and priceType eq 'Consumption' and serviceName eq 'Bandwidth' "
                "and productName eq 'Rtn Preference: MGN' and meterName eq 'Standard Data Transfer Out'"
            ),
            f"West Europe Premium Global Network MGN meter {expected_meter}, "
            f"tier starting at {boundary} GB; effective {item.get('effectiveStartDate')}.",
        )
        output.append({
            "up_to": _decimal_string(upper),
            "price": {
                "rate": _decimal_string(rate),
                "unit": "USD/GB",
                "source": source,
                "limitations": "Public USD consumption retail rate for the exact MGN meter.",
            },
        })
    if not output or len(output) > 4:
        raise LivePricingError(provider, "egress", "the current MGN meter has an unsupported tier schedule.")
    output[-1]["up_to"] = _decimal_string(cap)
    if output[-1]["up_to"] != existing_tiers[-1]["up_to"]:
        raise LivePricingError(provider, "egress", "the MGN tiers do not cover the reviewed model cap.")
    return output


def _azure_items(filters: str, component: str) -> list[dict]:
    url = _azure_query_url(filters)
    items = []
    for _ in range(_AZURE_PAGE_LIMIT):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname != "prices.azure.com":
            raise LivePricingError("Microsoft Azure", component, "the Retail Prices API returned an untrusted pagination URL.")
        request = Request(url, headers={"Accept": "application/json", "User-Agent": "Cloudselect-live-pricing/1"})
        try:
            with urlopen(request, timeout=_HTTP_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            raise LivePricingError(
                "Microsoft Azure", component,
                f"Retail Prices request failed ({error.__class__.__name__}); verify network access to prices.azure.com.",
            ) from error
        if not isinstance(payload, dict) or not isinstance(payload.get("Items"), list):
            raise LivePricingError("Microsoft Azure", component, "the Retail Prices API returned an invalid response.")
        items.extend(row for row in payload["Items"] if isinstance(row, dict))
        next_url = payload.get("NextPageLink")
        if not next_url:
            return items
        url = next_url
    raise LivePricingError(
        "Microsoft Azure", component,
        f"the exact Retail Prices filters exceeded the {_AZURE_PAGE_LIMIT}-page bound; narrow the query.",
    )


def _azure_query_url(filters: str) -> str:
    query = urlencode({
        "api-version": _AZURE_API_VERSION,
        "currencyCode": "'USD'",
        "$filter": filters,
    })
    return f"{_AZURE_API}?{query}"


def _azure_current_item(items: list[dict], meter_id: str, component: str) -> dict:
    today = date.today()

    def is_current(item: dict) -> bool:
        start = date.fromisoformat(item["effectiveStartDate"][:10])
        end_value = item.get("effectiveEndDate")
        end = date.fromisoformat(end_value[:10]) if end_value else None
        return start <= today and (end is None or end >= today)

    matching = [
        item for item in items
        if str(item.get("meterId", "")).lower() == meter_id.lower()
        and item.get("currencyCode") == "USD"
        and item.get("priceType", item.get("type")) == "Consumption"
        and item.get("effectiveStartDate")
    ]
    if not matching:
        raise LivePricingError(
            "Microsoft Azure", component,
            f"the filtered Retail Prices response did not contain the reviewed meter {meter_id}; verify its current mapping.",
        )
    try:
        matching = [item for item in matching if is_current(item)]
        matching.sort(key=lambda item: item["effectiveStartDate"], reverse=True)
    except (TypeError, ValueError) as error:
        raise LivePricingError("Microsoft Azure", component, "the meter returned an invalid effective date.") from error
    if not matching:
        raise LivePricingError("Microsoft Azure", component, "the reviewed meter has no currently effective price.")
    latest = matching[0]["effectiveStartDate"]
    selected = [item for item in matching if item["effectiveStartDate"] == latest]
    if len(selected) != 1:
        raise LivePricingError("Microsoft Azure", component, "the reviewed meter has ambiguous current prices.")
    return selected[0]


def _azure_live_rate(
    item: dict, meter_id: str, region: str, sku: str, unit: str, component: str, *, sku_field: str
) -> Decimal:
    if (str(item.get("meterId", "")).lower() != meter_id.lower()
            or str(item.get("armRegionName", "")).lower() != region.lower()
            or item.get(sku_field) != sku
            or item.get("priceType", item.get("type")) != "Consumption"
            or item.get("currencyCode") != "USD"
            or item.get("unitOfMeasure") != unit):
        raise LivePricingError("Microsoft Azure", component, "the returned meter does not match the exact USD consumption scope.")
    if any("windows" in str(item.get(key, "")).lower() for key in ("productName", "skuName", "meterName")):
        raise LivePricingError("Microsoft Azure", component, "a Windows meter was returned; the model requires Linux without a separately licensed image.")
    try:
        return _decimal(item.get("retailPrice"), component)
    except ValueError as error:
        raise LivePricingError("Microsoft Azure", component, str(error)) from error


def _tier_capacity(max_gib: int) -> int:
    capacities = {4: 1, 8: 2, 16: 3, 32: 4, 64: 6, 128: 10}
    try:
        return capacities[max_gib]
    except KeyError as error:
        raise LivePricingError(
            "Microsoft Azure", "disk",
            f"the pricing model contains an unreviewed Standard SSD size of {max_gib} GiB.",
        ) from error


def _mark_profile_unavailable(profile: dict, error: LivePricingError) -> None:
    """Clear snapshot rates for a provider whose live refresh failed."""
    provider = profile["provider"]
    reason = f"Live rate unavailable for {provider} ({error.component}): {error.reason} No snapshot rate was used."
    profile["conditions"] = f"{profile['conditions']} {reason}"
    reference = {
        "Amazon Web Services": _AWS_API_DOC,
        "Microsoft Azure": _AZURE_API,
        "Google Cloud": "https://docs.cloud.google.com/billing/docs/reference/rest/v1/services.skus/list",
    }.get(provider)
    if reference is None:
        raise error

    def clear(rate: dict) -> None:
        rate["rate"] = None
        rate["source"] = _source(reference, reason)
        rate["limitations"] = reason

    clear(profile["compute"])
    disk = profile["disk"]
    if disk["capacity_rate"] is not None:
        clear(disk["capacity_rate"])
    for tier in disk["tiers"]:
        clear(tier["price"])
    for tier in profile["egress"]["tiers"]:
        clear(tier["price"])
    for item in profile["additional"]:
        clear(item["price"])


def _refresh_google_profile(profile: dict) -> None:
    provider = profile["provider"]
    try:
        import google.auth
        from google.auth.transport.requests import Request as GoogleAuthRequest
    except ImportError as error:
        raise LivePricingError(
            provider, "credentials", "install google-auth and configure Application Default Credentials (ADC)."
        ) from error

    try:
        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-billing.readonly"]
        )
        credentials.refresh(GoogleAuthRequest())
        token = credentials.token
        if not token:
            raise RuntimeError("ADC returned no access token.")
    except Exception as error:
        raise LivePricingError(
            provider, "credentials",
            "Google Cloud Billing ADC authentication failed. Run `gcloud auth application-default login` "
            "with the cloud-billing.readonly scope and verify billing catalog access "
            f"({error.__class__.__name__}).",
        ) from error

    skus = _google_list_skus(token)
    core = _google_find_sku(
        skus, lambda description: "e2 instance core" in description and "belgium" in description, "compute core"
    )
    ram = _google_find_sku(
        skus, lambda description: "e2 instance ram" in description and "belgium" in description, "compute RAM"
    )
    core_rate = _google_single_rate(core, {"h", "hour"}, "compute core")
    ram_rate = _google_single_rate(
        ram, {"giby.h", "giby hour", "gibibyte hour"}, "compute RAM"
    )
    profile["compute"]["rate"] = _decimal_string(core_rate + Decimal(4) * ram_rate)
    profile["compute"]["source"] = _source(
        _GOOGLE_API_DOC,
        f"Cloud Billing Catalog API, Belgium (europe-west1), E2 shared-core e2-medium; "
        f"one sustained core ({core['skuId']}) plus 4 GiB RAM ({ram['skuId']}), OnDemand USD rates.",
    )
    profile["compute"]["limitations"] = (
        "Compute rate combines the E2 shared-core sustained core and 4 GiB RAM public OnDemand rates. "
        "This is not a sustained performance claim."
    )

    disk = _google_find_sku(
        skus, lambda description: "balanced pd capacity" in description and "belgium" in description, "balanced disk"
    )
    profile["disk"]["capacity_rate"]["rate"] = _decimal_string(
        _google_single_rate(disk, {"giby.mo", "giby month", "gibibyte month"}, "balanced disk")
    )
    profile["disk"]["capacity_rate"]["source"] = _source(
        _GOOGLE_API_DOC,
        f"Cloud Billing Catalog API, Belgium (europe-west1), zonal pd-balanced provisioned capacity; "
        f"SKU {disk['skuId']}, OnDemand USD rate.",
    )

    egress = _google_find_sku(
        skus,
        lambda description: "data transfer out" in description
        and "europe" in description and ("premium" in description or "network" in description),
        "internet egress to Europe",
    )
    egress_tiers = _google_tier_rates(
        egress, {"giby", "gibibyte"}, "internet egress to Europe"
    )
    paid_tiers = [row for row in egress_tiers if row[1] > 0]
    model_tiers = profile["egress"]["tiers"]
    if not paid_tiers or len(paid_tiers) != len(model_tiers):
        raise LivePricingError(
            provider, "internet egress to Europe",
            "the live SKU tier schedule differs from the supported comparison model.",
        )
    for index, ((start, rate), tier) in enumerate(zip(paid_tiers, model_tiers)):
        api_boundary = paid_tiers[index + 1][0] if index + 1 < len(paid_tiers) else None
        model_boundary = _decimal(tier["up_to"], "Google egress boundary") if tier["up_to"] is not None else None
        if model_boundary != api_boundary:
            raise LivePricingError(
                provider, "internet egress to Europe",
                "the live SKU tier boundaries differ from the supported comparison model.",
            )
        tier["price"]["rate"] = _decimal_string(rate)
        tier["price"]["source"] = _source(
            _GOOGLE_API_DOC,
            f"Cloud Billing Catalog API, Premium Tier internet transfer out to Europe from Belgium; "
            f"SKU {egress['skuId']}, tier starting at {start} GiB, OnDemand USD rate.",
        )
    profile["egress"]["limitations"] = (
        "Live Premium Tier SKU rates for Europe; no account-level free allowance is assumed. "
        "The API pricing schedule is checked against the supported tier boundaries."
    )


def _google_list_skus(access_token: str) -> list[dict]:
    token = None
    skus = []
    for _ in range(_GOOGLE_PAGE_LIMIT):
        params = {"currencyCode": "USD", "pageSize": 5000}
        if token:
            params["pageToken"] = token
        url = f"{_GOOGLE_API}?{urlencode(params)}"
        request = Request(url, headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "Cloudselect-live-pricing/1",
        })
        try:
            with urlopen(request, timeout=_HTTP_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            raise LivePricingError(
                "Google Cloud", "catalog",
                f"Cloud Billing Catalog request failed ({error.__class__.__name__}); verify ADC access and API connectivity.",
            ) from error
        if not isinstance(payload, dict) or not isinstance(payload.get("skus"), list):
            raise LivePricingError("Google Cloud", "catalog", "Cloud Billing Catalog returned an invalid response.")
        skus.extend(row for row in payload["skus"] if isinstance(row, dict))
        token = payload.get("nextPageToken")
        if not token:
            return skus
    raise LivePricingError(
        "Google Cloud", "catalog",
        f"Cloud Billing Catalog exceeded the {_GOOGLE_PAGE_LIMIT}-page bound; the service SKU list changed unexpectedly.",
    )


def _google_find_sku(skus: list[dict], matches, component: str) -> dict:
    candidates = []
    for sku in skus:
        description = str(sku.get("description", "")).casefold()
        regions = sku.get("serviceRegions", [])
        category = sku.get("category", {})
        if (matches(description) and "europe-west1" in regions
                and category.get("usageType") == "OnDemand"):
            candidates.append(sku)
    if len(candidates) != 1:
        raise LivePricingError(
            "Google Cloud", component,
            f"expected one exact OnDemand SKU for Belgium (europe-west1), found {len(candidates)}.",
        )
    return candidates[0]


def _google_price_info(sku: dict, component: str) -> dict:
    infos = sku.get("pricingInfo", [])
    if not infos:
        raise LivePricingError("Google Cloud", component, "the SKU has no current pricing information.")
    current = max(infos, key=lambda row: row.get("effectiveTime", ""))
    expression = current.get("pricingExpression")
    if not isinstance(expression, dict) or not expression.get("usageUnit"):
        raise LivePricingError("Google Cloud", component, "the SKU pricing expression is incomplete.")
    return expression


def _google_tier_rates(sku: dict, units: set[str], component: str) -> list[tuple[Decimal, Decimal]]:
    expression = _google_price_info(sku, component)
    if str(expression["usageUnit"]).casefold() not in units:
        raise LivePricingError("Google Cloud", component, f"the SKU unit {expression['usageUnit']} is unsupported.")
    rates = expression.get("tieredRates")
    if not isinstance(rates, list) or not rates:
        raise LivePricingError("Google Cloud", component, "the SKU has no tiered USD rates.")
    output = []
    for rate in rates:
        try:
            start = _decimal(rate.get("startUsageAmount"), component)
            money = rate["unitPrice"]
            if money.get("currencyCode") != "USD":
                raise ValueError("non-USD unit price")
            amount = Decimal(str(money.get("units", "0"))) + Decimal(str(money.get("nanos", 0))) / Decimal(10**9)
        except (KeyError, AttributeError, TypeError, ValueError, InvalidOperation) as error:
            raise LivePricingError("Google Cloud", component, "the SKU returned an invalid USD tier.") from error
        if not amount.is_finite() or amount < 0:
            raise LivePricingError("Google Cloud", component, "the SKU returned an invalid USD unit price.")
        output.append((start, amount))
    output.sort(key=lambda row: row[0])
    if output[0][0] != 0 or len({row[0] for row in output}) != len(output):
        raise LivePricingError("Google Cloud", component, "the SKU tier boundaries are invalid.")
    return output


def _google_single_rate(sku: dict, units: set[str], component: str) -> Decimal:
    rates = _google_tier_rates(sku, units, component)
    if len(rates) != 1:
        raise LivePricingError("Google Cloud", component, "the SKU did not return one un-tiered OnDemand rate.")
    return rates[0][1]


def _source(url: str, scope: str) -> dict:
    return {"url": url, "accessed_on": date.today().isoformat(), "scope": scope}


def _decimal(value, component: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"{component}: invalid decimal price or tier boundary") from error
    if not result.is_finite() or result < 0:
        raise ValueError(f"{component}: expected a finite non-negative price or tier boundary")
    return result


def _decimal_string(value: Decimal) -> str:
    return format(value, "f")
