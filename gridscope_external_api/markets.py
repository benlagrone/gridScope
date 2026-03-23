from __future__ import annotations

from typing import List

from .contract import MarketDefinition


MARKETS = (
    MarketDefinition(
        slug="tx-statewide",
        name="Texas Statewide",
        summary="Statewide Texas parcel screening against the current GridScope data stack.",
        state_codes=["TX"],
        config_path="config.real.tx.yaml",
        delivery_status="pilot",
        is_default=True,
    ),
    MarketDefinition(
        slug="tx-houston-1h",
        name="Texas Houston 1H",
        summary="Houston 1-hour market cut for faster parcel evaluation and parity checks.",
        state_codes=["TX"],
        config_path="config.real.tx.houston1h.yaml",
        delivery_status="pilot",
    ),
    MarketDefinition(
        slug="tx-iah-20mw",
        name="Texas IAH 20MW",
        summary="IAH-focused market cut for higher-capacity Texas screening.",
        state_codes=["TX"],
        config_path="config.real.tx.iah20mw.pdf.yaml",
        delivery_status="pilot",
    ),
    MarketDefinition(
        slug="tx-iah-10mi-groupa",
        name="Texas IAH 10mi Group A",
        summary="IAH 10-mile market cut used for targeted parcel review.",
        state_codes=["TX"],
        config_path="config.real.tx.iah10mi.groupa.yaml",
        delivery_status="pilot",
    ),
    MarketDefinition(
        slug="demo-local",
        name="Demo Local",
        summary="Small local dataset for isolated API development and tests.",
        state_codes=["OR"],
        config_path="config.demo.yaml",
        delivery_status="pilot",
    ),
)


def list_markets() -> List[MarketDefinition]:
    return [market.model_copy(deep=True) for market in MARKETS]


def get_market(slug: str) -> MarketDefinition:
    normalized = str(slug or "").strip().lower()
    for market in MARKETS:
        if market.slug == normalized:
            return market.model_copy(deep=True)
    raise KeyError("Unknown market: {slug}".format(slug=slug))


def get_default_market() -> MarketDefinition:
    for market in MARKETS:
        if market.is_default:
            return market.model_copy(deep=True)
    return MARKETS[0].model_copy(deep=True)
