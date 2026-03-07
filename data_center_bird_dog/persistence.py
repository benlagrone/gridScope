from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    inspect,
    select,
    text,
)
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class TableRegistry:
    parcels: Table
    runs: Table


def initialize_database(
    db_url: str,
    parcels_table_name: str = "parcels_scored",
    runs_table_name: str = "pipeline_runs",
) -> tuple[Engine, TableRegistry]:
    engine = create_engine(db_url, future=True)
    metadata = MetaData()

    parcels_table = Table(
        parcels_table_name,
        metadata,
        Column("parcel_id", String, nullable=False),
        Column("owner_name", String, nullable=True),
        Column("owner_type", String, nullable=True),
        Column("acreage", Float, nullable=False),
        Column("zoning", String, nullable=True),
        Column("distance_transmission_m", Float, nullable=False),
        Column("distance_fiber_m", Float, nullable=False),
        Column("distance_substation_m", Float, nullable=True),
        Column("distance_power_m", Float, nullable=True),
        Column("within_water_district", Boolean, nullable=False),
        Column("floodplain_overlap_pct", Float, nullable=False),
        Column("nearest_substation_id", String, nullable=True),
        Column("nearest_substation_kv", Float, nullable=True),
        Column("substation_tier", String, nullable=True),
        Column("substation_strength_score", Integer, nullable=True),
        Column("substation_strength_tier", String, nullable=True),
        Column("substation_strength_reason", String, nullable=True),
        Column("nearby_ehv_corridor_count", Integer, nullable=True),
        Column("regional_pending_mw", Float, nullable=True),
        Column("substation_upgrade_mva", Float, nullable=True),
        Column("substation_upgrade_year", Float, nullable=True),
        Column("inferred_mw_band", String, nullable=True),
        Column("inferred_mw_score", Integer, nullable=True),
        Column("inferred_mw_reason", String, nullable=True),
        Column("inferred_mw_confidence", String, nullable=True),
        Column("inferred_mw_estimated_range_mw", String, nullable=True),
        Column("score", Integer, nullable=False),
        Column("run_timestamp", DateTime(timezone=True), nullable=False),
    )

    runs_table = Table(
        runs_table_name,
        metadata,
        # Separate run registry allows clean delta tracking even when zero parcels qualify.
        Column("run_timestamp", DateTime(timezone=True), primary_key=True, nullable=False),
        Column("qualifying_count", Integer, nullable=False),
    )

    metadata.create_all(engine)
    _ensure_parcels_columns(engine, parcels_table_name)
    return engine, TableRegistry(parcels=parcels_table, runs=runs_table)


def get_latest_run_timestamp(engine: Engine, tables: TableRegistry) -> datetime | None:
    query = (
        select(tables.runs.c.run_timestamp)
        .order_by(tables.runs.c.run_timestamp.desc())
        .limit(1)
    )
    with engine.connect() as conn:
        return conn.execute(query).scalar_one_or_none()


def load_run_frame(
    engine: Engine,
    tables: TableRegistry,
    run_timestamp: datetime | None,
) -> pd.DataFrame:
    if run_timestamp is None:
        return _empty_scored_frame()
    query = select(tables.parcels).where(tables.parcels.c.run_timestamp == run_timestamp)
    return pd.read_sql(query, engine)


def persist_run(
    engine: Engine,
    tables: TableRegistry,
    scored: pd.DataFrame,
    run_timestamp: datetime,
) -> None:
    required_cols = [
        "parcel_id",
        "owner_name",
        "acreage",
        "zoning",
        "distance_transmission_m",
        "distance_fiber_m",
        "within_water_district",
        "floodplain_overlap_pct",
        "score",
    ]
    missing = [col for col in required_cols if col not in scored.columns]
    if missing:
        raise ValueError(f"Scored dataframe missing required DB columns: {missing}")

    insert_cols = [
        "parcel_id",
        "owner_name",
        "owner_type",
        "acreage",
        "zoning",
        "distance_transmission_m",
        "distance_fiber_m",
        "distance_substation_m",
        "distance_power_m",
        "within_water_district",
        "floodplain_overlap_pct",
        "nearest_substation_id",
        "nearest_substation_kv",
        "substation_tier",
        "substation_strength_score",
        "substation_strength_tier",
        "substation_strength_reason",
        "nearby_ehv_corridor_count",
        "regional_pending_mw",
        "substation_upgrade_mva",
        "substation_upgrade_year",
        "inferred_mw_band",
        "inferred_mw_score",
        "inferred_mw_reason",
        "inferred_mw_confidence",
        "inferred_mw_estimated_range_mw",
        "score",
    ]
    existing_scored_cols = [col for col in insert_cols if col in scored.columns]
    insert_df = scored[existing_scored_cols].copy()
    for col in insert_cols:
        if col not in insert_df.columns:
            insert_df[col] = None
    insert_df = insert_df[insert_cols]
    insert_df["within_water_district"] = insert_df["within_water_district"].fillna(False).astype(bool)
    insert_df["run_timestamp"] = run_timestamp
    insert_df = insert_df.where(pd.notna(insert_df), None)

    with engine.begin() as conn:
        conn.execute(
            tables.runs.insert(),
            [{"run_timestamp": run_timestamp, "qualifying_count": int(len(scored))}],
        )
        if not insert_df.empty:
            conn.execute(tables.parcels.insert(), insert_df.to_dict(orient="records"))


def compute_deltas(
    current_scored: pd.DataFrame,
    previous_scored: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    if "parcel_id" not in current_scored.columns:
        raise ValueError("Current scored dataframe must include parcel_id.")
    if "parcel_id" not in previous_scored.columns:
        previous_scored = _empty_scored_frame()

    current = current_scored.copy()
    previous = previous_scored.copy()

    current["parcel_id"] = current["parcel_id"].astype(str)
    previous["parcel_id"] = previous["parcel_id"].astype(str)

    current_ids = set(current["parcel_id"].tolist())
    previous_ids = set(previous["parcel_id"].tolist())

    new_ids = current_ids - previous_ids
    dropped_ids = previous_ids - current_ids

    new_df = current.loc[current["parcel_id"].isin(new_ids)].copy()
    dropped_df = previous.loc[previous["parcel_id"].isin(dropped_ids)].copy()

    if "score" in new_df.columns:
        new_df = new_df.sort_values("score", ascending=False)
    if "score" in dropped_df.columns:
        dropped_df = dropped_df.sort_values("score", ascending=False)
    return new_df.reset_index(drop=True), dropped_df.reset_index(drop=True)


def _empty_scored_frame() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "parcel_id",
            "owner_name",
            "owner_type",
            "acreage",
            "zoning",
            "distance_transmission_m",
            "distance_fiber_m",
            "distance_substation_m",
            "distance_power_m",
            "within_water_district",
            "floodplain_overlap_pct",
            "nearest_substation_id",
            "nearest_substation_kv",
            "substation_tier",
            "substation_strength_score",
            "substation_strength_tier",
            "substation_strength_reason",
            "nearby_ehv_corridor_count",
            "regional_pending_mw",
            "substation_upgrade_mva",
            "substation_upgrade_year",
            "inferred_mw_band",
            "inferred_mw_score",
            "inferred_mw_reason",
            "inferred_mw_confidence",
            "inferred_mw_estimated_range_mw",
            "score",
            "run_timestamp",
        ]
    )


def _ensure_parcels_columns(engine: Engine, parcels_table_name: str) -> None:
    inspector = inspect(engine)
    existing_cols = {col["name"] for col in inspector.get_columns(parcels_table_name)}
    required_cols = {
        "owner_type": "TEXT",
        "distance_substation_m": "FLOAT",
        "distance_power_m": "FLOAT",
        "nearest_substation_id": "TEXT",
        "nearest_substation_kv": "FLOAT",
        "substation_tier": "TEXT",
        "substation_strength_score": "INTEGER",
        "substation_strength_tier": "TEXT",
        "substation_strength_reason": "TEXT",
        "nearby_ehv_corridor_count": "INTEGER",
        "regional_pending_mw": "FLOAT",
        "substation_upgrade_mva": "FLOAT",
        "substation_upgrade_year": "FLOAT",
        "inferred_mw_band": "TEXT",
        "inferred_mw_score": "INTEGER",
        "inferred_mw_reason": "TEXT",
        "inferred_mw_confidence": "TEXT",
        "inferred_mw_estimated_range_mw": "TEXT",
    }
    missing_cols = {name: sql_type for name, sql_type in required_cols.items() if name not in existing_cols}
    if not missing_cols:
        return

    with engine.begin() as conn:
        for col_name, sql_type in missing_cols.items():
            conn.execute(
                text(f"ALTER TABLE {parcels_table_name} ADD COLUMN {col_name} {sql_type}")
            )
