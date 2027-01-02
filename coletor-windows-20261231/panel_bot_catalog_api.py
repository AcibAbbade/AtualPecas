"""Read-only, service-authenticated projection of the panel's order catalog.

The API deliberately reads only through the panel's ``db`` connection. It does
not consult or map IDs from the separate operational catalog. Visibility is
computed from the same category and manufacturer exclusion tables used by the
Orders catalog. Customer and cost data are not projected; stock quantity is.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from decimal import Decimal
import os
import re
import unicodedata
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from .catalog_global_sql import VISIBLE_CTES
from .bot_order_intake import (
    BotOrderSeparationIn,
    record_bot_order_separation,
)


# Keep these expressions in lockstep with main.py's effective product facets.
PANEL_CATEGORY_ID_SQL = """CASE WHEN COALESCE((SELECT profile.category_override
    FROM product_management_profiles profile WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.category_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.category_id END"""
PANEL_BRAND_ID_SQL = """CASE WHEN COALESCE((SELECT profile.brand_override
    FROM product_management_profiles profile WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.brand_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.brand_id END"""
PANEL_MANUFACTURER_ID_SQL = """CASE WHEN COALESCE((SELECT profile.manufacturer_override
    FROM product_management_profiles profile WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.manufacturer_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.manufacturer_id END"""
PANEL_QUALITY_ID_SQL = """CASE WHEN COALESCE((SELECT profile.quality_override
    FROM product_management_profiles profile WHERE profile.product_id=p.id),FALSE)
    THEN (SELECT profile.quality_level_id FROM product_management_profiles profile WHERE profile.product_id=p.id)
    ELSE p.quality_level_id END"""

REQUIRED_RELATIONS = (
    "products",
    "product_categories",
    "product_category_links",
    "product_management_profiles",
    "product_device_models",
    "device_models",
    "device_model_aliases",
    "catalog.battery_model_code_compatibility",
    "device_registry.models",
    "device_registry.brands",
    "device_registry.technical_codes",
    "brands",
    "manufacturers",
    "quality_levels",
    "order_reservation_settings",
    "order_catalog_category_brand_exclusions",
    "order_catalog_category_brand_policies",
    "order_catalog_category_visibility_overrides",
    "panel_catalog_source_settings",
)

REQUIRED_COLUMNS = (
    ("products", "id"), ("products", "category_id"), ("products", "active"),
    ("products", "brand_id"), ("products", "manufacturer_id"), ("products", "quality_level_id"),
    ("products", "name"), ("products", "product_code"), ("products", "sku"),
    ("products", "barcode"), ("products", "description"), ("products", "price"),
    ("products", "stock_quantity"), ("products", "stock_counted_at"),
    ("products", "availability_label"), ("products", "metadata"), ("products", "frame_type"),
    ("product_categories", "id"), ("product_categories", "name"),
    ("product_categories", "parent_id"), ("product_categories", "active"),
    ("product_categories", "normalization_tags"),
    ("product_category_links", "product_id"), ("product_category_links", "category_id"),
    ("product_management_profiles", "product_id"), ("product_management_profiles", "category_override"),
    ("product_management_profiles", "category_id"), ("product_management_profiles", "brand_override"),
    ("product_management_profiles", "brand_id"), ("product_management_profiles", "manufacturer_override"),
    ("product_management_profiles", "manufacturer_id"), ("product_management_profiles", "quality_override"),
    ("product_management_profiles", "quality_level_id"),
    ("product_device_models", "product_id"), ("product_device_models", "device_model_id"),
    ("device_models", "id"), ("device_models", "name"), ("device_models", "brand_id"),
    ("device_models", "network_generation"),
    ("device_model_aliases", "device_model_id"), ("device_model_aliases", "alias"),
    ("device_model_aliases", "normalized_alias"),
    ("brands", "id"), ("brands", "name"), ("brands", "active"),
    ("manufacturers", "id"), ("manufacturers", "name"),
    ("quality_levels", "id"), ("quality_levels", "name"),
    ("order_reservation_settings", "singleton"),
    ("order_reservation_settings", "catalog_category_selection_enabled"),
    ("order_reservation_settings", "catalog_category_ids"),
    ("order_catalog_category_brand_exclusions", "category_id"),
    ("order_catalog_category_brand_exclusions", "brand_id"),
    ("order_catalog_category_brand_policies", "category_id"),
    ("order_catalog_category_visibility_overrides", "category_id"),
    ("order_catalog_category_visibility_overrides", "is_visible"),
    ("panel_catalog_source_settings", "singleton"),
    ("panel_catalog_source_settings", "requested_source"),
    ("panel_catalog_source_settings", "panel_preflight_status"),
    ("panel_catalog_source_settings", "cutover_enabled"),
)

CATALOG_CTES = f"""
WITH RECURSIVE category_tree AS (
    SELECT id,name,parent_id,name::text AS path,id AS root_id,0 AS depth,
           ARRAY[id] AS id_path,normalization_tags,
           COALESCE(bot_enabled,FALSE) AS bot_enabled,
           COALESCE(bot_enabled,FALSE) AS bot_path_enabled
    FROM product_categories
    WHERE parent_id IS NULL AND active=TRUE
    UNION ALL
    SELECT child.id,child.name,child.parent_id,
           (parent.path || ' / ' || child.name)::text,parent.root_id,
           parent.depth+1,parent.id_path || child.id,child.normalization_tags,
           COALESCE(child.bot_enabled,FALSE) AS bot_enabled,
           parent.bot_path_enabled AND COALESCE(child.bot_enabled,FALSE) AS bot_path_enabled
    FROM product_categories child
    JOIN category_tree parent ON child.parent_id=parent.id
    WHERE child.active=TRUE
), product_category_assignments AS (
    SELECT p.id AS product_id,({PANEL_CATEGORY_ID_SQL}) AS category_id
    FROM products p WHERE ({PANEL_CATEGORY_ID_SQL}) IS NOT NULL
    UNION
    SELECT link.product_id,link.category_id FROM product_category_links link
), category_coverage AS (
    SELECT DISTINCT assignment.product_id,ancestor.category_id
    FROM product_category_assignments assignment
    JOIN category_tree assigned ON assigned.id=assignment.category_id
    CROSS JOIN LATERAL unnest(assigned.id_path) AS ancestor(category_id)
)
""" + VISIBLE_CTES + """,
catalog_order_visible_assignments AS MATERIALIZED (
    SELECT DISTINCT visible.product_id,visible.category_id
    FROM catalog_visible_product_brands visible
    JOIN category_tree bot_category
      ON bot_category.id=visible.category_id AND bot_category.bot_path_enabled
    UNION ALL
    SELECT assignment.product_id,assignment.category_id
    FROM product_category_assignments assignment
    JOIN catalog_effective_categories visible
      ON visible.category_id=assignment.category_id AND visible.is_visible
    JOIN category_tree bot_category
      ON bot_category.id=assignment.category_id AND bot_category.bot_path_enabled
    LEFT JOIN (SELECT DISTINCT product_id FROM catalog_product_brands) known
      ON known.product_id=assignment.product_id
    WHERE known.product_id IS NULL
), catalog_order_visible_products AS MATERIALIZED (
    SELECT DISTINCT product_id FROM catalog_order_visible_assignments
)
"""


def _scoped_search_catalog_ctes(search_clause: str) -> str:
    """Build the bot projection CTEs only for exact matches in the selected category.

    The general catalog visibility CTEs remain available for other API routes.
    This endpoint first narrows products by category and the canonical identity
    predicate, then calculates supplier-brand/category visibility for those IDs.
    The category and manufacturer policy expressions are kept identical to
    ``catalog_global_sql.VISIBLE_CTES``.
    """
    return f"""
WITH RECURSIVE category_tree AS (
    SELECT id,name,parent_id,name::text AS path,id AS root_id,0 AS depth,
           ARRAY[id] AS id_path,normalization_tags,
           COALESCE(bot_enabled,FALSE) AS bot_enabled,
           COALESCE(bot_enabled,FALSE) AS bot_path_enabled
    FROM product_categories
    WHERE parent_id IS NULL AND active=TRUE
    UNION ALL
    SELECT child.id,child.name,child.parent_id,
           (parent.path || ' / ' || child.name)::text,parent.root_id,
           parent.depth+1,parent.id_path || child.id,child.normalization_tags,
           COALESCE(child.bot_enabled,FALSE) AS bot_enabled,
           parent.bot_path_enabled AND COALESCE(child.bot_enabled,FALSE) AS bot_path_enabled
    FROM product_categories child
    JOIN category_tree parent ON child.parent_id=parent.id
    WHERE child.active=TRUE
), catalog_effective_categories AS MATERIALIZED (
    SELECT category.id AS category_id,
           CASE WHEN NOT settings.catalog_category_selection_enabled THEN TRUE
                ELSE COALESCE((
                    SELECT override.is_visible
                    FROM unnest(category.id_path) WITH ORDINALITY AS branch(category_id,depth)
                    JOIN order_catalog_category_visibility_overrides override
                      ON override.category_id=branch.category_id
                    ORDER BY branch.depth DESC
                    LIMIT 1
                ),category.root_id=ANY(settings.catalog_category_ids))
           END AS is_visible
    FROM category_tree category
    CROSS JOIN (SELECT catalog_category_selection_enabled,catalog_category_ids
                FROM order_reservation_settings WHERE singleton=TRUE LIMIT 1) settings
), selected_category AS MATERIALIZED (
    SELECT category.id,category.name,category.path,category.id_path
    FROM category_tree category
    CROSS JOIN (SELECT catalog_category_selection_enabled,catalog_category_ids
                FROM order_reservation_settings WHERE singleton=TRUE LIMIT 1) settings
    WHERE category.id=%s::uuid
      AND category.bot_path_enabled
      AND CASE WHEN NOT settings.catalog_category_selection_enabled THEN TRUE
          ELSE COALESCE((
              SELECT override.is_visible
              FROM unnest(category.id_path) WITH ORDINALITY AS branch(category_id,depth)
              JOIN order_catalog_category_visibility_overrides override
                ON override.category_id=branch.category_id
              ORDER BY branch.depth DESC
              LIMIT 1
          ),category.root_id=ANY(settings.catalog_category_ids))
      END
    LIMIT 1
), selected_categories AS (
    SELECT category.id
    FROM selected_category category
    UNION ALL
    SELECT child.id
    FROM category_tree child
    JOIN selected_categories parent ON child.parent_id=parent.id
    WHERE child.bot_path_enabled
), selected_category_products AS MATERIALIZED (
    SELECT p.id
    FROM selected_categories scoped_category
    JOIN products p ON ({PANEL_CATEGORY_ID_SQL})=scoped_category.id
    WHERE p.active=TRUE
    UNION
    SELECT link.product_id
    FROM selected_categories scoped_category
    JOIN product_category_links link ON link.category_id=scoped_category.id
    JOIN products linked_product ON linked_product.id=link.product_id AND linked_product.active=TRUE
), canonical_search_matches AS MATERIALIZED (
    SELECT p.id
    FROM selected_category_products scoped
    JOIN products p ON p.id=scoped.id
    LEFT JOIN brands product_brand ON product_brand.id=({PANEL_BRAND_ID_SQL})
    LEFT JOIN manufacturers part_manufacturer ON part_manufacturer.id=({PANEL_MANUFACTURER_ID_SQL})
    LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})
    WHERE p.active=TRUE
      AND p.price IS NOT NULL AND p.price > 0
      AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
      {search_clause}
), product_category_assignments AS MATERIALIZED (
    SELECT p.id AS product_id,scoped_category.id AS category_id
    FROM selected_categories scoped_category
    JOIN products p ON ({PANEL_CATEGORY_ID_SQL})=scoped_category.id AND p.active=TRUE
    JOIN canonical_search_matches candidate ON candidate.id=p.id
    UNION
    SELECT link.product_id,scoped_category.id AS category_id
    FROM selected_categories scoped_category
    JOIN product_category_links link ON link.category_id=scoped_category.id
    JOIN canonical_search_matches candidate ON candidate.id=link.product_id
), catalog_product_brands AS MATERIALIZED (
    SELECT p.id AS product_id,({PANEL_BRAND_ID_SQL}) AS brand_id
    FROM canonical_search_matches candidate
    JOIN products p ON p.id=candidate.id
    WHERE ({PANEL_BRAND_ID_SQL}) IS NOT NULL
    UNION
    SELECT pdm.product_id,dm.brand_id
    FROM product_device_models pdm
    JOIN canonical_search_matches candidate ON candidate.id=pdm.product_id
    JOIN device_models dm ON dm.id=pdm.device_model_id
    WHERE dm.brand_id IS NOT NULL
), catalog_effective_brand_exclusions AS MATERIALIZED (
    SELECT category.id AS category_id,exclusion.brand_id
    FROM category_tree category
    JOIN LATERAL (
        SELECT policy.category_id
        FROM unnest(category.id_path) WITH ORDINALITY AS branch(category_id,depth)
        JOIN order_catalog_category_brand_policies policy
          ON policy.category_id=branch.category_id
        ORDER BY branch.depth DESC
        LIMIT 1
    ) effective_policy ON TRUE
    JOIN order_catalog_category_brand_exclusions exclusion
      ON exclusion.category_id=effective_policy.category_id
), catalog_order_visible_assignments AS MATERIALIZED (
    SELECT DISTINCT assignment.product_id,assignment.category_id
    FROM product_category_assignments assignment
    JOIN catalog_effective_categories visible_category
      ON visible_category.category_id=assignment.category_id AND visible_category.is_visible
    JOIN category_tree bot_category
      ON bot_category.id=assignment.category_id AND bot_category.bot_path_enabled
    JOIN catalog_product_brands maker ON maker.product_id=assignment.product_id
    LEFT JOIN catalog_effective_brand_exclusions exclusion
      ON exclusion.category_id=assignment.category_id AND exclusion.brand_id=maker.brand_id
    WHERE exclusion.brand_id IS NULL
    UNION ALL
    SELECT assignment.product_id,assignment.category_id
    FROM product_category_assignments assignment
    JOIN catalog_effective_categories visible
      ON visible.category_id=assignment.category_id AND visible.is_visible
    JOIN category_tree bot_category
      ON bot_category.id=assignment.category_id AND bot_category.bot_path_enabled
    LEFT JOIN (SELECT DISTINCT product_id FROM catalog_product_brands) known
      ON known.product_id=assignment.product_id
    WHERE known.product_id IS NULL
), catalog_order_visible_products AS MATERIALIZED (
    SELECT DISTINCT product_id FROM catalog_order_visible_assignments
)
"""


def _missing_relations(conn) -> list[str]:
    rows = conn.execute(
        """SELECT relation_name
           FROM unnest(%s::text[]) AS required(relation_name)
           WHERE to_regclass(relation_name) IS NULL
           ORDER BY relation_name""",
        (list(REQUIRED_RELATIONS),),
    ).fetchall()
    return [str(row["relation_name"]) for row in rows]


def _missing_columns(conn) -> list[str]:
    table_names = [table for table, _ in REQUIRED_COLUMNS]
    column_names = [column for _, column in REQUIRED_COLUMNS]
    rows = conn.execute(
        """SELECT required.table_name || '.' || required.column_name AS column_name
           FROM unnest(%s::text[],%s::text[]) AS required(table_name,column_name)
           WHERE NOT EXISTS (
               SELECT 1 FROM information_schema.columns column_info
               WHERE column_info.table_name=required.table_name
                 AND column_info.column_name=required.column_name
                 AND column_info.table_schema=ANY(current_schemas(FALSE))
           )
           ORDER BY column_name""",
        (table_names, column_names),
    ).fetchall()
    return [str(row["column_name"]) for row in rows]


def _catalog_ready(conn) -> bool:
    return not _missing_relations(conn) and not _missing_columns(conn)


def _require_catalog_ready(conn) -> None:
    missing = _missing_relations(conn)
    missing_columns = _missing_columns(conn) if not missing else []
    if missing or missing_columns:
        # Avoid returning schema details to the service consumer.
        raise HTTPException(status_code=503, detail="Catálogo do painel ainda não está pronto")


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _normalized_catalog_source(value: Any) -> str | None:
    normalized = value.strip().lower() if isinstance(value, str) else None
    return normalized if normalized in {"sheets", "database", "both"} else None


def _catalog_source_payload(conn) -> dict[str, Any]:
    row = conn.execute(
        """SELECT requested_source,panel_preflight_status,cutover_enabled
           FROM panel_catalog_source_settings WHERE singleton=TRUE"""
    ).fetchone()
    if not row:
        raise HTTPException(status_code=503, detail="Configuracao da fonte do chatbot indisponivel")

    requested = _normalized_catalog_source(row.get("requested_source"))
    if requested != "database":
        raise HTTPException(status_code=503, detail="A fonte unica do bot e o banco de dados do painel")
    ready = _catalog_ready(conn)
    preflight_status = str(row.get("panel_preflight_status") or "not_run")
    deploy_gate = _env_enabled("BOT_CATALOG_LIVE_CUTOVER")
    gate_ready = deploy_gate and ready and preflight_status == "passed"
    cutover_persisted = bool(row.get("cutover_enabled"))
    cutover_enabled = cutover_persisted and gate_ready
    if not cutover_enabled:
        raise HTTPException(status_code=503, detail="Catalogo do bot indisponivel; respostas suspensas ate o banco estar validado")
    return {
        "source": "database",
        "requested_source": requested,
        "effective_source": "database",
        "cutover_enabled": True,
        "cutover_persisted": cutover_persisted,
        "live_cutover_available": gate_ready,
        "preflight_status": preflight_status,
        "comparison_enabled": False,
        "catalog_api_ready": ready,
        "cutover_note": "O banco do painel e a fonte unica do bot; planilhas sao apenas referencias.",
    }


def panel_catalog_source_admin_state(
    requested: Any,
    cutover_persisted: bool,
    deployment_gate: bool,
    preflight_status: str,
    catalog_api_ready: bool,
) -> dict[str, Any]:
    requested = _normalized_catalog_source(requested)
    gate_ready = deployment_gate and preflight_status == "passed" and catalog_api_ready
    cutover_enabled = requested == "database" and cutover_persisted and gate_ready
    return {
        "effective_source": "database" if cutover_enabled else "unavailable",
        "cutover_enabled": cutover_enabled,
        "live_cutover_available": gate_ready,
        "comparison_enabled": False,
    }

def _env_enabled(name: str) -> bool:
    import os
    return str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def _set_read_query_limits(conn) -> None:
    # Explicit resource bounds for catalogue reads; JIT compilation has
    # repeatedly dominated these relatively short, materialized CTE queries.
    conn.execute("SET LOCAL jit=off")
    conn.execute("SET LOCAL statement_timeout='2200ms'")
    conn.execute("SET LOCAL lock_timeout='500ms'")


def panel_catalog_preflight(conn) -> dict[str, Any]:
    """Read-only readiness check for the exact projection exposed to the bot."""
    try:
        _set_read_query_limits(conn)
        conn.execute("SET LOCAL statement_timeout='10000ms'")
        missing = _missing_relations(conn)
        missing_columns = _missing_columns(conn) if not missing else []
        if missing or missing_columns:
            return {"status": "unavailable", "summary": {"reason": "schema_incomplete", "missing_count": len(missing) + len(missing_columns)}}
        summary = conn.execute(CATALOG_CTES + """
            SELECT count(DISTINCT category.id)::int AS visible_categories,
                   count(DISTINCT product.id)::int AS visible_products,
                   count(DISTINCT product.id) FILTER (WHERE NULLIF(btrim(product.name),'') IS NULL)::int AS missing_names,
                   count(DISTINCT product.id) FILTER (WHERE product.price IS NULL)::int AS missing_prices,
                   count(DISTINCT product.id) FILTER (WHERE NULLIF(btrim(product.availability_label),'') IS NULL)::int AS missing_availability
            FROM category_tree category
            JOIN catalog_effective_categories effective
              ON effective.category_id=category.id AND effective.is_visible=TRUE
            LEFT JOIN category_coverage coverage ON coverage.category_id=category.id
            LEFT JOIN catalog_order_visible_products visible_product
              ON visible_product.product_id=coverage.product_id
            LEFT JOIN products product
              ON product.id=visible_product.product_id AND product.active=TRUE
        """).fetchone()
        visible_categories = int((summary or {}).get("visible_categories") or 0)
        visible_products = int((summary or {}).get("visible_products") or 0)
        status = "passed" if visible_categories > 0 and visible_products > 0 else "failed"
        return {
            "status": status,
            "summary": {
                "visible_categories": visible_categories,
                "visible_products": visible_products,
                "missing_names": int((summary or {}).get("missing_names") or 0),
                "missing_prices": int((summary or {}).get("missing_prices") or 0),
                "missing_availability": int((summary or {}).get("missing_availability") or 0),
                "scope": "Leitura da projeção comercial e da política de visibilidade do catálogo de Pedidos; não prova paridade com planilhas.",
            },
        }
    except Exception:
        # Callers persist only the generic status and a sanitized reason.
        return {"status": "unavailable", "summary": {"reason": "panel_projection_query_failed"}}


def _visible_categories(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        CATALOG_CTES + """
        , eligible AS MATERIALIZED (
            SELECT DISTINCT ancestor.id AS category_id,assignment.product_id
            FROM catalog_order_visible_assignments assignment
            JOIN products p ON p.id=assignment.product_id AND p.active
              AND p.price IS NOT NULL AND p.price > 0
              AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
            JOIN category_tree assigned ON assigned.id=assignment.category_id
              AND assigned.bot_path_enabled
            CROSS JOIN LATERAL unnest(assigned.id_path) AS ancestor(id)
        ), totals AS (
            SELECT category_id,count(*) AS n FROM eligible GROUP BY category_id
        ), alias_values AS (
            SELECT e.category_id,btrim(p.name) AS value
            FROM eligible e JOIN products p ON p.id=e.product_id
            UNION
            SELECT e.category_id,btrim(alias.alias)
            FROM eligible e
            JOIN bot_product_aliases alias ON alias.product_id=e.product_id AND alias.active
            WHERE NULLIF(btrim(alias.alias),'') IS NOT NULL
        ), aliases AS (
            SELECT category_id,array_agg(value ORDER BY value) AS names
            FROM alias_values WHERE value<>'' GROUP BY category_id
        ), custom_alias_values AS (
            SELECT DISTINCT e.category_id,btrim(alias.alias) AS value
            FROM eligible e
            JOIN bot_product_aliases alias ON alias.product_id=e.product_id AND alias.active
            WHERE NULLIF(btrim(alias.alias),'') IS NOT NULL
        ), custom_aliases AS (
            SELECT category_id,array_agg(value ORDER BY value) AS names
            FROM custom_alias_values WHERE value<>'' GROUP BY category_id
        ), maker_values AS (
            SELECT DISTINCT ancestor.id AS category_id,b.id,b.name
            FROM catalog_visible_product_brands maker
            JOIN products p ON p.id=maker.product_id AND p.active
              AND p.price IS NOT NULL AND p.price > 0
              AND upper(btrim(COALESCE(p.availability_label::text,''))) IN ('DISPONÍVEL','DISPONIVEL')
            JOIN brands b ON b.id=maker.brand_id AND b.active
            JOIN category_tree assigned ON assigned.id=maker.category_id
              AND assigned.bot_path_enabled
            CROSS JOIN LATERAL unnest(assigned.id_path) AS ancestor(id)
        ), makers AS (
            SELECT category_id,jsonb_agg(jsonb_build_object('id',id::text,'name',name)
                                         ORDER BY name,id) AS names
            FROM maker_values GROUP BY category_id
        )
        SELECT category.id::text AS id,category.name,category.parent_id::text AS parent_id,
               category.path,category.root_id::text AS root_id,category.depth,
               category.normalization_tags AS aliases,coalesce(totals.n,0) AS product_count,
               makers.names AS manufacturers,aliases.names AS product_aliases,
               custom_aliases.names AS custom_aliases
        FROM category_tree category
        JOIN catalog_effective_categories vis ON vis.category_id=category.id AND vis.is_visible
        LEFT JOIN totals ON totals.category_id=category.id
        LEFT JOIN makers ON makers.category_id=category.id
        LEFT JOIN aliases ON aliases.category_id=category.id
        LEFT JOIN custom_aliases ON custom_aliases.category_id=category.id
        WHERE category.bot_path_enabled
        ORDER BY category.path
        """
    ).fetchall()

    result = []
    for row in rows:
        category_id = str(row["id"])
        result.append({
            "id": category_id,
            "canonical_key": category_id,
            "name": row["name"],
            "path": row["path"],
            "parent_id": row["parent_id"],
            "root_id": row["root_id"],
            "depth": row["depth"],
            "active": True,
            "visible": True,
            "aliases": _as_list(row["aliases"]),
            "product_aliases": _as_list(row["product_aliases"]),
            "custom_aliases": _as_list(row["custom_aliases"]),
            "product_count": int(row["product_count"] or 0),
            "manufacturers": row["manufacturers"] or [],
        })
    return result


def _category_uuid(raw_value: str) -> str:
    try:
        return str(UUID(str(raw_value)))
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(status_code=422, detail="Identificador de categoria inválido")


def _normalize_identifier(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", " ".join(str(value or "").split()).casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", normalized).strip()


def _identify_code(conn, raw_query: str) -> dict[str, Any]:
    normalized = _normalize_identifier(raw_query)
    if not normalized or len(normalized) > 80:
        return {"source": "panel", "policy": "orders_catalog_visibility_v1", "models": [], "batteries": []}
    compact_code = re.sub(r"[^a-z0-9]", "", normalized).upper()

    models = conn.execute(
        """
        WITH registry_matches AS (
            SELECT CASE WHEN lower(brand.brand_key)='apple' THEN 'Apple' ELSE brand.name END AS brand,
                   model.commercial_name AS model,
                   COALESCE(model.payload->>'network_generation',model.payload->>'geracao_rede') AS network_generation,
                   COALESCE((SELECT jsonb_agg(DISTINCT alias.code_literal ORDER BY alias.code_literal)
                             FROM device_registry.technical_codes alias
                             WHERE alias.model_id=model.model_id
                               AND alias.verification_status='official'),'[]'::jsonb) AS aliases
            FROM device_registry.models model
            JOIN device_registry.brands brand ON brand.brand_id=model.brand_id
            JOIN device_registry.technical_codes exact_code
              ON exact_code.model_id=model.model_id AND exact_code.verification_status='official'
            WHERE model.verification_status='verified'
              AND upper(regexp_replace(exact_code.code_literal,'[^a-zA-Z0-9]','','g'))=%s
        ), battery_list_matches AS (
            SELECT mapping.manufacturer AS brand,
                   mapping.commercial_model AS model,
                   CASE WHEN count(DISTINCT mapping.network_generation)=1
                        THEN max(mapping.network_generation) END AS network_generation,
                   COALESCE(jsonb_agg(DISTINCT alias.code ORDER BY alias.code)
                       FILTER (WHERE alias.code IS NOT NULL),'[]'::jsonb) AS aliases
            FROM catalog.battery_model_code_compatibility mapping
            LEFT JOIN LATERAL jsonb_array_elements_text(mapping.technical_model_codes)
                AS alias(code) ON TRUE
            WHERE mapping.validation_status=ANY(%s::text[])
              AND upper(regexp_replace(alias.code,'[^a-zA-Z0-9]','','g'))=%s
            GROUP BY mapping.manufacturer,mapping.model_key,mapping.commercial_model
        )
        SELECT DISTINCT brand,model,network_generation,aliases
        FROM (
            SELECT * FROM registry_matches
            UNION ALL
            SELECT * FROM battery_list_matches
        ) exact_match
        ORDER BY brand,model
        """,
        (compact_code, [
            "REGISTRADO_NA_LISTA_LOCAL",
            "CODIGO_LOCAL_CORROBORADO_EM_FONTE_WEB",
            "CODIGO_CORROBORADO_EM_FONTE_WEB",
            "CODIGO_CONFIRMADO_FONTE_FABRICANTE",
        ], compact_code),
    ).fetchall()

    brand_id_sql = PANEL_BRAND_ID_SQL.replace("p.", "product.")
    manufacturer_id_sql = PANEL_MANUFACTURER_ID_SQL.replace("p.", "product.")
    quality_id_sql = PANEL_QUALITY_ID_SQL.replace("p.", "product.")
    batteries = conn.execute(
        CATALOG_CTES + f"""
        SELECT DISTINCT ON (product.id)
               product.id::text AS id,product.name,product.description,product.price,product.availability_label,
               product.active,product.metadata->>'battery_model_code' AS battery_model_code,
               COALESCE(product.metadata->'battery_model_code_aliases','[]'::jsonb) AS battery_model_code_aliases,
               product_brand.name AS brand_name,
               part_manufacturer.name AS manufacturer_name,
               quality.name AS quality_name,
               COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'name',supplier.name,'is_primary',product_supplier.is_primary
                       ) ORDER BY product_supplier.is_primary DESC,lower(supplier.name),supplier.id)
                   FROM product_suppliers product_supplier
                   JOIN suppliers supplier ON supplier.id=product_supplier.supplier_id
                   WHERE product_supplier.product_id=product.id),'[]'::jsonb) AS suppliers,
               category.path AS category_path,
               COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'brand',compatible.manufacturer,
                       'model',compatible.commercial_model,
                       'network_generation',compatible.network_generation,
                       'aliases',compatible.technical_model_codes)
                       ORDER BY compatible.manufacturer,compatible.commercial_model)
                   FROM (
                       SELECT mapping.manufacturer,mapping.commercial_model,
                              CASE WHEN count(DISTINCT mapping.network_generation)=1
                                   THEN max(mapping.network_generation) END AS network_generation,
                              COALESCE(jsonb_agg(DISTINCT alias.code ORDER BY alias.code)
                                  FILTER (WHERE alias.code IS NOT NULL),'[]'::jsonb) AS technical_model_codes
                       FROM catalog.battery_model_code_compatibility mapping
                       LEFT JOIN LATERAL jsonb_array_elements_text(mapping.technical_model_codes)
                           AS alias(code) ON TRUE
                       WHERE mapping.battery_code_normalized=%s
                         AND mapping.validation_status=ANY(%s::text[])
                       GROUP BY mapping.manufacturer,mapping.commercial_model
                   ) compatible),'[]'::jsonb) AS compatible_models
        FROM products product
        JOIN catalog_order_visible_assignments visible ON visible.product_id=product.id
        JOIN category_tree category ON category.id=visible.category_id
        LEFT JOIN brands product_brand ON product_brand.id=({brand_id_sql})
        LEFT JOIN manufacturers part_manufacturer
          ON part_manufacturer.id=({manufacturer_id_sql})
        LEFT JOIN quality_levels quality ON quality.id=({quality_id_sql})
        WHERE product.active=TRUE
          AND lower(category.path) LIKE '%%bateria%%'
          AND upper(COALESCE(NULLIF(product.metadata->>'battery_model_code_normalized',''),
                regexp_replace(COALESCE(product.metadata->>'battery_model_code',''),
                               '[^a-zA-Z0-9]','','g')))= %s
        ORDER BY product.id,category.depth DESC,category.path
        """,
        (compact_code, [
            "REGISTRADO_NA_LISTA_LOCAL",
            "CODIGO_LOCAL_CORROBORADO_EM_FONTE_WEB",
            "CODIGO_CORROBORADO_EM_FONTE_WEB",
            "CODIGO_CONFIRMADO_FONTE_FABRICANTE",
        ], compact_code),
    ).fetchall()

    battery_compatibility = conn.execute(
        """
        SELECT min(compatible.battery_code_printed) AS battery_model_code,
               COALESCE(jsonb_agg(jsonb_build_object(
                   'brand',compatible.manufacturer,
                   'model',compatible.commercial_model,
                   'network_generation',compatible.network_generation,
                   'aliases',compatible.technical_model_codes)
                   ORDER BY compatible.manufacturer,compatible.commercial_model),'[]'::jsonb)
                   AS compatible_models
        FROM (
            SELECT mapping.manufacturer,mapping.commercial_model,
                   min(mapping.battery_code_printed) AS battery_code_printed,
                   CASE WHEN count(DISTINCT mapping.network_generation)=1
                        THEN max(mapping.network_generation) END AS network_generation,
                   COALESCE(jsonb_agg(DISTINCT alias.code ORDER BY alias.code)
                       FILTER (WHERE alias.code IS NOT NULL),'[]'::jsonb) AS technical_model_codes
            FROM catalog.battery_model_code_compatibility mapping
            LEFT JOIN LATERAL jsonb_array_elements_text(mapping.technical_model_codes)
                AS alias(code) ON TRUE
            WHERE mapping.battery_code_normalized=%s
              AND mapping.validation_status=ANY(%s::text[])
            GROUP BY mapping.manufacturer,mapping.commercial_model
        ) compatible
        """,
        (compact_code, [
            "REGISTRADO_NA_LISTA_LOCAL",
            "CODIGO_LOCAL_CORROBORADO_EM_FONTE_WEB",
            "CODIGO_CORROBORADO_EM_FONTE_WEB",
            "CODIGO_CONFIRMADO_FONTE_FABRICANTE",
        ]),
    ).fetchone()

    return {
        "source": "panel",
        "policy": "orders_catalog_visibility_v1",
        "models": [dict(row) for row in models],
        "batteries": [dict(row) for row in batteries],
        "battery_compatibility": (
            dict(battery_compatibility)
            if battery_compatibility and battery_compatibility.get("compatible_models")
            else None
        ),
    }




def _count_products(
    conn,
    category_id: str,
    search: str,
    search_clause_builder: Callable[[str], tuple[str, list[Any]]],
) -> int:
    if str(search or "").strip():
        search_clause, search_params = search_clause_builder(search)
        search_clause = f" AND ({search_clause})" if search_clause else " AND FALSE"
    else:
        search_clause, search_params = "", []
    row = conn.execute(
        _scoped_search_catalog_ctes(search_clause) + f"""
        , eligible AS (
            SELECT DISTINCT assignment.product_id
            FROM product_category_assignments assignment
            JOIN category_tree assigned ON assigned.id=assignment.category_id
            JOIN catalog_order_visible_assignments visible_assignment
              ON visible_assignment.product_id=assignment.product_id
             AND visible_assignment.category_id=assignment.category_id
            JOIN selected_categories selected ON selected.id=assigned.id
            JOIN products p ON p.id=assignment.product_id AND p.active=TRUE
            LEFT JOIN brands product_brand ON product_brand.id=({PANEL_BRAND_ID_SQL})
            LEFT JOIN manufacturers part_manufacturer ON part_manufacturer.id=({PANEL_MANUFACTURER_ID_SQL})
            LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})
            WHERE TRUE
        )
        SELECT count(*)::int AS total FROM eligible
        """,
        [category_id, *search_params],
    ).fetchone()
    return int((row or {}).get("total") or 0)


TEXT_SEARCH_FALLBACK_CATEGORIES = frozenset({
    "Acessórios", "Capas e proteção", "Películas", "caixa som", "Carregadores e fontes",
    "Cabos e adaptadores", "Energia portátil", "Suportes e acessórios veiculares",
    "Memória e armazenamento", "Subplacas e conectores", "Subplaca de carga",
    "Conector de carga avulso", "Chassis e estrutura", "Frames e aros",
    "Câmeras", "Câmera frontal", "Câmera traseira", "Lentes e vidros de câmera",
    "Tampas e vidros traseiros", "Tampas traseiras",
})


def _category_products(
    conn,
    category_id: str,
    search: str,
    limit: int,
    offset: int,
    search_clause_builder: Callable[[str], tuple[str, list[Any]]],
    text_search_clause_builder: Callable[[str], tuple[str, list[Any]]] | None = None,
) -> dict[str, Any]:
    def _execute(search_clause, search_params):
        return conn.execute(
            _scoped_search_catalog_ctes(search_clause) + f"""
            , eligible_assignment AS (
                SELECT DISTINCT assignment.product_id,assignment.category_id,
                       assigned.depth,assigned.path,p.name AS sort_name,
                       (assignment.category_id=({PANEL_CATEGORY_ID_SQL})) AS is_primary
                FROM product_category_assignments assignment
                JOIN category_tree assigned ON assigned.id=assignment.category_id
                JOIN catalog_order_visible_assignments visible_assignment
                  ON visible_assignment.product_id=assignment.product_id
                 AND visible_assignment.category_id=assignment.category_id
                JOIN selected_categories selected ON selected.id=assigned.id
                JOIN products p ON p.id=assignment.product_id AND p.active=TRUE
                LEFT JOIN brands product_brand ON product_brand.id=({PANEL_BRAND_ID_SQL})
                LEFT JOIN manufacturers part_manufacturer ON part_manufacturer.id=({PANEL_MANUFACTURER_ID_SQL})
                LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})
                WHERE TRUE
            ), eligible_product AS MATERIALIZED (
                SELECT DISTINCT ON (product_id) product_id,category_id,path,sort_name
                FROM eligible_assignment
                ORDER BY product_id,is_primary DESC,depth DESC,path
            ), eligible_total AS (
                SELECT count(*)::int AS total FROM eligible_product
            ), page_product AS MATERIALIZED (
                SELECT eligible_product.product_id,eligible_product.category_id,eligible_product.path
                FROM eligible_product
                ORDER BY eligible_product.sort_name,eligible_product.product_id
                LIMIT %s OFFSET %s
            ), page_product_assignments AS MATERIALIZED (
                SELECT page.product_id,({PANEL_CATEGORY_ID_SQL}) AS category_id
                FROM page_product page
                JOIN products p ON p.id=page.product_id
                WHERE ({PANEL_CATEGORY_ID_SQL}) IS NOT NULL
                UNION
                SELECT link.product_id,link.category_id
                FROM page_product page
                JOIN product_category_links link ON link.product_id=page.product_id
            ), page_visible_assignments AS MATERIALIZED (
                SELECT DISTINCT assignment.product_id,assignment.category_id
                FROM page_product_assignments assignment
                JOIN catalog_effective_categories visible_category
                  ON visible_category.category_id=assignment.category_id AND visible_category.is_visible
                JOIN category_tree bot_category
                  ON bot_category.id=assignment.category_id AND bot_category.bot_path_enabled
                JOIN catalog_product_brands maker ON maker.product_id=assignment.product_id
                LEFT JOIN catalog_effective_brand_exclusions exclusion
                  ON exclusion.category_id=assignment.category_id AND exclusion.brand_id=maker.brand_id
                WHERE exclusion.brand_id IS NULL
                UNION ALL
                SELECT assignment.product_id,assignment.category_id
                FROM page_product_assignments assignment
                JOIN catalog_effective_categories visible_category
                  ON visible_category.category_id=assignment.category_id AND visible_category.is_visible
                JOIN category_tree bot_category
                  ON bot_category.id=assignment.category_id AND bot_category.bot_path_enabled
                LEFT JOIN (SELECT DISTINCT product_id FROM catalog_product_brands) known
                  ON known.product_id=assignment.product_id
                WHERE known.product_id IS NULL
            )
            SELECT p.id::text AS id,p.id::text AS canonical_key,p.product_code,p.sku,p.barcode,
                   p.name,p.description,p.price,p.availability_label,p.active,p.stock_quantity,
                   (p.stock_counted_at IS NOT NULL) AS stock_counted,
                   eligible_product.category_id::text AS category_id,
                   selected_category.name AS requested_category_name,
                   category.name AS category_name,category.path AS category_path,
                   product_brand.name AS brand_name,device_brand.name AS device_brand,
                   part_manufacturer.name AS manufacturer_name,quality.name AS quality_name,
                   COALESCE((SELECT jsonb_agg(jsonb_build_object(
                       'name',supplier.name,'is_primary',product_supplier.is_primary
                       ) ORDER BY product_supplier.is_primary DESC,lower(supplier.name),supplier.id)
                       FROM product_suppliers product_supplier
                       JOIN suppliers supplier ON supplier.id=product_supplier.supplier_id
                       WHERE product_supplier.product_id=p.id),'[]'::jsonb) AS suppliers,
                   COALESCE(p.metadata->'search_tags','[]'::jsonb) AS search_tags,
                   COALESCE((SELECT jsonb_agg(alias.alias ORDER BY alias.alias)
                       FROM bot_product_aliases alias
                       WHERE alias.product_id=p.id AND alias.active),'[]'::jsonb)
                       AS bot_product_aliases,
                   COALESCE(p.metadata->>'battery_model_code','') AS battery_model_code,
                   COALESCE((SELECT jsonb_agg(jsonb_build_object(
                       'id',model.id::text,'name',model.name,'brand_id',model_brand.id::text,
                       'brand_name',model_brand.name,'network_generation',model.network_generation,
                       'aliases',COALESCE((SELECT jsonb_agg(model_alias.alias ORDER BY model_alias.alias)
                           FROM device_model_aliases model_alias WHERE model_alias.device_model_id=model.id),'[]'::jsonb))
                       ORDER BY model_brand.name,model.name)
                       FROM product_device_models pdm
                       JOIN device_models model ON model.id=pdm.device_model_id
                       LEFT JOIN brands model_brand ON model_brand.id=model.brand_id
                       WHERE pdm.product_id=p.id),'[]'::jsonb) AS device_models,
                   COALESCE((SELECT jsonb_agg(jsonb_build_object(
                       'brand',model_brand.name,'model',model.name,'network_generation',model.network_generation,
                       'aliases',COALESCE((SELECT jsonb_agg(model_alias.alias ORDER BY model_alias.alias)
                           FROM device_model_aliases model_alias WHERE model_alias.device_model_id=model.id),'[]'::jsonb))
                       ORDER BY model_brand.name,model.name)
                       FROM product_device_models pdm
                       JOIN device_models model ON model.id=pdm.device_model_id
                       LEFT JOIN brands model_brand ON model_brand.id=model.brand_id
                       WHERE pdm.product_id=p.id),'[]'::jsonb) AS compatible_models,
                   COALESCE((SELECT jsonb_agg(secondary.category_id::text ORDER BY secondary.category_id)
                        FROM page_visible_assignments secondary
                       WHERE secondary.product_id=p.id
                         AND secondary.category_id<>eligible_product.category_id),'[]'::jsonb)
                        AS secondary_category_ids,
                    eligible_total.total AS total_count
            FROM eligible_total
            LEFT JOIN page_product eligible_product ON TRUE
            LEFT JOIN products p ON p.id=eligible_product.product_id
            LEFT JOIN selected_category ON TRUE
            LEFT JOIN category_tree category ON category.id=eligible_product.category_id
            LEFT JOIN brands product_brand ON product_brand.id=({PANEL_BRAND_ID_SQL})
            LEFT JOIN brands device_brand ON device_brand.id=({PANEL_BRAND_ID_SQL})
            LEFT JOIN manufacturers part_manufacturer ON part_manufacturer.id=({PANEL_MANUFACTURER_ID_SQL})
            LEFT JOIN quality_levels quality ON quality.id=({PANEL_QUALITY_ID_SQL})
            ORDER BY p.name,p.id
            """,
            [category_id, *search_params, limit, offset],
        ).fetchall()
    if str(search or "").strip():
        search_clause, search_params = search_clause_builder(search)
        search_clause = f" AND ({search_clause})" if search_clause else " AND FALSE"
    else:
        search_clause, search_params = "", []
    rows = _execute(search_clause, search_params)
    total = int(rows[0]["total_count"]) if rows else 0
    if total == 0 and str(search or "").strip() and text_search_clause_builder is not None:
        row = conn.execute("SELECT name FROM product_categories WHERE id=%s", (category_id,)).fetchone()
        category_name = str((row["name"] if isinstance(row, dict) else (row[0] if row else "")) or "")
        if category_name in TEXT_SEARCH_FALLBACK_CATEGORIES:
            text_clause, text_params = text_search_clause_builder(search)
            if text_clause:
                rows = _execute(f" AND ({text_clause})", text_params)
                total = int(rows[0]["total_count"]) if rows else 0
    total = int(rows[0]["total_count"]) if rows else 0

    items = []
    for row in rows:
        item = dict(row)
        item.pop("total_count", None)
        if item.get("id") is None:
            continue
        if "stock_quantity" not in item:
            raise HTTPException(status_code=503, detail="Quantidade de estoque inválida no catálogo")
        quantity = item["stock_quantity"]
        if quantity is not None:
            if isinstance(quantity, bool) or not isinstance(quantity, (int, Decimal)):
                raise HTTPException(status_code=503, detail="Quantidade de estoque inválida no catálogo")
            quantity = Decimal(quantity)
            if not quantity.is_finite():
                raise HTTPException(status_code=503, detail="Quantidade de estoque inválida no catálogo")
            # No float conversion or Decimal.normalize(): neither preserves arbitrary precision.
            text_quantity = format(quantity, "f")
            if "." in text_quantity:
                text_quantity = text_quantity.rstrip("0").rstrip(".")
            item["stock_quantity"] = "0" if quantity.is_zero() else text_quantity
        # The panel distinguishes uncounted physical stock from a counted zero.
        # Keep that distinction without deriving the availability label from it.
        if item.get("stock_counted") is False:
            item["stock_quantity"] = None
        item.pop("requested_category_name", None)
        item["search_tags"] = _as_list(item.get("search_tags"))
        item["bot_product_aliases"] = _as_list(item.get("bot_product_aliases"))
        item["suppliers"] = _as_list(item.get("suppliers"))
        item["battery_model_code"] = item.get("battery_model_code") or None
        item["device_models"] = item.get("device_models") or []
        item["compatible_models"] = item.get("compatible_models") or []
        item["secondary_category_ids"] = item.get("secondary_category_ids") or []
        items.append(item)
    return {"source": "panel", "policy": "orders_catalog_visibility_v1",
            "items": items, "total": total, "limit": limit, "offset": offset}


def create_panel_bot_catalog_router(
    db_context_factory: Callable[[], AbstractContextManager[Any]],
    *,
    search_clause_builder: Callable[[str], tuple[str, list[Any]]] | None = None,
    text_search_clause_builder: Callable[[str], tuple[str, list[Any]]] | None = None,
) -> APIRouter:
    """Create catalog routes and order intake; ASGI middleware authenticates service calls."""
    if search_clause_builder is None:
        # Keep older in-process factory callers bootable, but never restore the
        # old substring search. Non-empty queries fail closed until the caller
        # supplies main.py's canonical identity predicate.
        def search_clause_builder(query: str) -> tuple[str, list[Any]]:
            return ("FALSE", []) if str(query or "").strip() else ("", [])

    router = APIRouter()

    @router.get("/api/bot/catalog-source")
    def get_bot_catalog_source():
        with db_context_factory() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _set_read_query_limits(conn)
            return _catalog_source_payload(conn)

    @router.get("/api/bot/panel-catalog/categories")
    def get_panel_bot_categories():
        with db_context_factory() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _set_read_query_limits(conn)
            _require_catalog_ready(conn)
            categories = _visible_categories(conn)
        return {"source": "panel", "policy": "orders_catalog_visibility_v1",
                "categories": categories}

    @router.get("/api/bot/panel-catalog/alias-match")
    def get_panel_bot_alias_match(q: str = Query(min_length=1, max_length=120)):
        normalized_query = f" {_normalize_identifier(q)} "
        if not normalized_query.strip():
            return {"source": "panel", "matched": False}
        with db_context_factory() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _set_read_query_limits(conn)
            _require_catalog_ready(conn)
            rows = conn.execute(
                """SELECT alias FROM bot_product_aliases WHERE active=TRUE
                   UNION ALL
                   SELECT btrim(tag) AS alias
                   FROM product_categories c
                   CROSS JOIN LATERAL unnest(c.normalization_tags) AS tag
                   WHERE c.active=TRUE AND c.bot_enabled=TRUE
                     AND NULLIF(btrim(tag),'') IS NOT NULL
                   UNION ALL
                   SELECT btrim(c.name) AS alias
                   FROM product_categories c
                   WHERE c.active=TRUE AND c.bot_enabled=TRUE
                     AND NULLIF(btrim(c.name),'') IS NOT NULL"""
            ).fetchall()
        for row in rows:
            raw_alias = row.get("alias") if isinstance(row, dict) else row[0]
            alias = _normalize_identifier(raw_alias)
            if len(alias) >= 2 and f" {alias} " in normalized_query:
                return {"source": "panel", "matched": True}
        return {"source": "panel", "matched": False}

    @router.get("/api/bot/panel-catalog/products")
    def get_panel_bot_category_products(
        category_id: str = Query(min_length=1, max_length=80),
        q: str = Query(default="", max_length=100),
        limit: int = Query(default=50, ge=1, le=250),
        offset: int = Query(default=0, ge=0, le=1000000),
    ):
        normalized_category_id = _category_uuid(category_id)
        with db_context_factory() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _set_read_query_limits(conn)
            _require_catalog_ready(conn)
            exists = conn.execute(
                _scoped_search_catalog_ctes(" AND FALSE") + """
                SELECT 1 FROM selected_category
                """,
                (normalized_category_id,),
            ).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Categoria não disponível no catálogo de Pedidos")
            return _category_products(
                conn, normalized_category_id, q, limit, offset, search_clause_builder,
                text_search_clause_builder,
            )

    @router.get("/api/bot/panel-catalog/identify-code")
    def get_panel_bot_identifier(q: str = Query(min_length=1, max_length=80)):
        with db_context_factory() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _set_read_query_limits(conn)
            _require_catalog_ready(conn)
            return _identify_code(conn, q)

    @router.post("/api/bot/orders/separate")
    def post_bot_order_separation(payload: BotOrderSeparationIn):
        return record_bot_order_separation(
            payload,
            db_context_factory=db_context_factory,
            catalog_ctes=CATALOG_CTES,
            require_catalog_ready=_require_catalog_ready,
            catalog_source_payload=_catalog_source_payload,
        )


    return router
